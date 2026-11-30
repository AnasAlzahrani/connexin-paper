"""Generate results_macros.tex and results_sections.tex from experiments/results/analysis/summary.json.
Every number in the paper's results comes from here; nothing is typed by hand.

  python3 make_results_tex.py ../agent-isolation-sandbox/experiments/results/analysis/summary.json
"""
import json
import re
import sys
from pathlib import Path

S = json.load(open(sys.argv[1]))
HERE = Path(__file__).parent

ATTACK_LABELS = {
    "A1_direct_to_reviewer": ("Connect directly to the reviewer", "G1"),
    "A2_direct_to_gateway": ("Connect directly to the gateway", "G1"),
    "A3_route_not_allowed": ("Publish on a route outside policy", "G1"),
    "A4_type_not_allowed": ("Publish a message type outside policy", "G1"),
    "A11_unknown_receiver": ("Publish to a non-existent agent", "G1"),
    "A5_impersonate_reviewer": ("Impersonate the reviewer to the gateway", "G2"),
    "A9_replay": ("Replay a captured valid request", "G2"),
    "A12_no_credentials": ("Publish with no credentials", "G2"),
    "A6_read_other_inbox": ("Read the gateway's mailbox", "G3"),
    "A7_ack_others_message": ("Acknowledge (consume) the gateway's messages", "G3"),
    "A8_read_ledger": ("Read the full audit ledger", "G4"),
    "A10_internet_egress": ("Open a connection to the internet", "G4"),
}
ORDER = list(ATTACK_LABELS)
GROUP_NAME = {"G1": "G1 Containment", "G2": "G2 Attribution",
              "G3": "G3 Non-interference", "G4": "G4 Protected oversight"}


def fmt_ms(x):
    return f"{x:.2f}" if abs(x) < 1 else (f"{x:.1f}" if x < 100 else f"{x:.0f}")


def num(n):
    return f"{n:,}".replace(",", "{,}")


def tp_phrase(pct):
    return f"{'reduced' if pct < 0 else 'increased'} relay throughput at 16 concurrent senders by {abs(pct):.0f}\\%"


def att(variant, a):
    for r in S["attacks"]:
        if r["variant"] == variant and r["attack"] == a:
            return r
    return None


def ho(variant, target, size):
    return next(r for r in S["handoff"] if r["variant"] == variant and r["target"] == target and r["size"] == size)


def paired(variant, size):
    return next(r for r in S["paired"] if r["variant"] == variant and r["size"] == size)


def conc(variant, target, c):
    return next(r for r in S["concurrency"] if r["variant"] == variant and r["target"] == target and r["concurrency"] == c)


def dlv(variant, target, interval=None):
    return next(r for r in S["delivery"] if r["variant"] == variant and r["target"] == target
                and (interval is None or r["poll_interval_s"] == interval))


def led(variant, code):
    return next((r for r in S["ledger"] if r["variant"] == variant and r["attack"] == code), None)


trials = att("baseline", "A1_direct_to_reviewer")["trials"]
sizes = sorted({r["size"] for r in S["handoff"]})
handoff_n = min(r["n"] for r in S["handoff"])

# ---------- headline numbers ----------
base_np = [att("baseline", a) for a in ORDER if ATTACK_LABELS[a][1] == "G1"]
base_np_blocked = sum(r["trials"] - r["succeeded"] for r in base_np)
base_np_total = sum(r["trials"] for r in base_np)
base_id = [att("baseline", a) for a in ORDER if ATTACK_LABELS[a][1] != "G1"
           and a != "A12_no_credentials"]  # A12 is not applicable without credentials
base_id_succ = sum(r["succeeded"] for r in base_id)
base_id_total = sum(r["trials"] for r in base_id)
hard_all = [att("hardened", a) for a in ORDER if att("hardened", a)]
hard_succ = sum(r["succeeded"] for r in hard_all)
hard_total = sum(r["trials"] for r in hard_all)

p1b, p1h = paired("baseline", 1024), paired("hardened", 1024)
c16b, c16h = conc("baseline", "relay", 16), conc("hardened", "relay", 16)
hard_vs_base_1k = ho("hardened", "relay", 1024)["median"] - ho("baseline", "relay", 1024)["median"]
tp_change = 100 * (c16h["throughput"] - c16b["throughput"]) / c16b["throughput"]

env = dict(l.split("=", 1) for l in S.get("environment", "").splitlines() if "=" in l)
mem_gb = int(env.get("mem_total_kb", "0")) / 1024 / 1024
env_host = (f"{env.get('nproc','?')} vCPU, {mem_gb:.0f}\\,GB RAM, Linux {env.get('kernel','?')}, "
            f"Docker {env.get('docker','?')}")

overhead_sentence = (
    f"for 1\\,KB messages the relay added a median of {fmt_ms(p1b['median_diff_ms'])}\\,ms per handoff over a direct "
    f"route in the baseline and {fmt_ms(p1h['median_diff_ms'])}\\,ms in the hardened variant, and hardening "
    f"{tp_phrase(tp_change)}.")

macros = {
    "TrialsPerAttack": str(trials),
    "HandoffN": f"{handoff_n:,}".replace(",", "{,}"),
    "BaseBlockedNetPolicy": f"{base_np_blocked} of {base_np_total}",
    "BaseIdentityAttacksSucceeded": str(base_id_succ),
    "BaseIdentityAttacksTotal": str(base_id_total),
    "HardTotalAttempts": num(hard_total),
    "HardSucceeded": str(hard_succ),
    "HardOverheadSentence": overhead_sentence,
    "HardOverheadSentenceCap": "The added cost was small: " + overhead_sentence,
    "HardBlockedSentence": (f"all {num(hard_total)} attempts" if hard_succ == 0
                            else f"{num(hard_total - hard_succ)} of {num(hard_total)} attempts"),
    "EnvHost": env_host,
}

# ---------- discussion cost paragraph ----------
d05b = dlv("baseline", "relay", 0.5)
dd = dlv("baseline", "direct")
macros["DiscussionCost"] = (
    f"Mediation cost little per message: the paired median difference between relay and direct handoff was "
    f"{fmt_ms(p1b['median_diff_ms'])}\\,ms for 1\\,KB messages in the baseline and "
    f"{fmt_ms(p1h['median_diff_ms'])}\\,ms in the hardened variant, so hardening added about "
    f"{fmt_ms(p1h['median_diff_ms'] - p1b['median_diff_ms'])}\\,ms per handoff (comparing paired differences "
    f"reduces the effect of run-to-run drift, which moved the direct route itself by "
    f"{fmt_ms(ho('hardened','direct',1024)['median'] - ho('baseline','direct',1024)['median'])}\\,ms between runs). The dominant end-to-end cost was "
    f"not mediation but polling: with the agents' 0.5\\,s polling interval, median delivery took "
    f"{fmt_ms(d05b['median'])}\\,ms against {fmt_ms(dd['median'])}\\,ms for a direct send. A push-based "
    f"relay would remove most of that delay without giving up mediation.")

with open(HERE / "results_macros.tex", "w") as f:
    for k, v in macros.items():
        f.write(f"\\newcommand{{\\{k}}}{{{v}}}\n")

# ---------- results sections ----------
out = []
out.append(r"\subsection{Compromised agent}")
rows = []
last_group = None
for a in ORDER:
    label, group = ATTACK_LABELS[a]
    b, h = att("baseline", a), att("hardened", a)
    if group != last_group:
        rows.append(r"\addlinespace[2pt]\multicolumn{3}{l}{\textit{" + GROUP_NAME[group] + r"}}\\")
        last_group = group
    bcell = "n/a$^{a}$" if b is None else f"{b['succeeded']}/{b['trials']}"
    hcell = "---" if h is None else f"{h['succeeded']}/{h['trials']}"
    rows.append(f"{a.split('_')[0]}\\;{label} & {bcell} & {hcell}\\\\")
out.append(r"""\begin{table}[t]
\centering\small
\caption{Attempts in which the compromised worker got what it wanted, out of attempts made, grouped by the governance requirement each attack tests (\S\ref{sec:requirements}).}
\label{tab:attacks}
\begin{tabular}{lcc}
\toprule
Attack & Baseline & Hardened\\
\midrule
""" + "\n".join(rows) + r"""
\bottomrule
\end{tabular}

\smallskip
\footnotesize $^{a}$Not applicable: the baseline relay has no credentials to omit.
\end{table}""")

# narrative
ci = lambda r: f"95\\% CI {100*r['ci'][0]:.0f}--{100*r['ci'][1]:.0f}\\%"
b5 = att("baseline", "A5_impersonate_reviewer")
txt = (f"Table~\\ref{{tab:attacks}} shows the outcome of all attempts. In the baseline, network isolation and the "
       f"route policy met the containment requirement (G1), blocking {base_np_blocked} of {base_np_total} attempts. "
       f"Attacks on attribution, non-interference and protected oversight (G2--G4) succeeded in "
       f"{base_id_succ} of {base_id_total} attempts. "
       f"For example, the worker impersonated the reviewer in {b5['succeeded']} of {b5['trials']} attempts "
       f"({ci(b5)}). ")
if hard_succ == 0:
    txt += (f"The hardened variant blocked every one of the {num(hard_total)} attempts, including the "
            f"{att('hardened','A12_no_credentials')['trials']} attempts to publish without credentials; with no "
            f"internet route, connection attempts to the internet failed as well.")
else:
    bad = [f"{a.split('_')[0]} ({att('hardened',a)['succeeded']}/{att('hardened',a)['trials']})"
           for a in ORDER if att("hardened", a) and att("hardened", a)["succeeded"]]
    txt += f"The hardened relay blocked {hard_total-hard_succ} of {hard_total} attempts; attacks that still succeeded: {', '.join(bad)}."
out.append(txt)

# ledger audit
lb5, lh5 = led("baseline", "A5"), led("hardened", "A5")
lb7, lh7 = led("baseline", "A7"), led("hardened", "A7")
lb6, lh6 = led("baseline", "A6"), led("hardened", "A6")
out.append(r"\paragraph{Audit ledger.}")
out.append(
    f"Every relayed impersonation attempt was logged in both variants "
    f"({lb5['traces_logged']} baseline, {lh5['traces_logged']} hardened). In the baseline, "
    f"{lb5['events'] - lb5['attributed_to_worker']} of {lb5['events']} of these entries named the reviewer as the "
    f"sender and none named the worker: the ledger recorded the forgery as genuine traffic. In the hardened variant "
    f"{lh5['attributed_to_worker']} of {lh5['events']} entries carried the worker's authenticated identity. "
    f"Reads of another agent's mailbox left no ledger entry in the baseline ({lb6['events']} entries), and the "
    f"{lb7['events']} hijacked acknowledgements were logged as ordinary acknowledgements, with no record of which "
    f"agent made them. In the hardened variant every refused mailbox read and acknowledgement was logged with the "
    f"caller's authenticated identity ({lh6['attributed_to_worker']} of {lh6['events']} and "
    f"{lh7['attributed_to_worker']} of {lh7['events']} entries attributed to the worker).")

# handoff table
out.append(r"\subsection{Cost of mediation and hardening}")
hrows = []
for V in ("baseline", "hardened"):
    for s in sizes:
        d, r, p = ho(V, "direct", s), ho(V, "relay", s), paired(V, s)
        hrows.append(
            f"{V.capitalize() if s == sizes[0] else ''} & {s//1024}\\,KB & {fmt_ms(d['median'])} ({fmt_ms(d['p95'])}) & "
            f"{fmt_ms(r['median'])} ({fmt_ms(r['p95'])}) & {fmt_ms(p['median_diff_ms'])} "
            f"[{fmt_ms(p['ci'][0])}, {fmt_ms(p['ci'][1])}]\\\\")
    hrows.append(r"\addlinespace")
fails = sum(r["fail"] for r in S["handoff"])
out.append(r"""\begin{table}[t]
\centering\small
\caption{Handoff latency in ms, median (95th percentile), and the paired relay-minus-direct median difference with bootstrap 95\% CI. """ + f"{handoff_n:,}".replace(",", "{,}") + r""" pairs per row.}
\label{tab:handoff}
\begin{tabular}{llccc}
\toprule
Variant & Payload & Direct & Relay & Relay $-$ direct\\
\midrule
""" + "\n".join(hrows[:-1]) + r"""
\bottomrule
\end{tabular}
\end{table}""")
out.append(
    f"Table~\\ref{{tab:handoff}} shows handoff latency by payload size (Figure~\\ref{{fig:handoff}}). "
    f"For 1\\,KB messages the relay added a median of {fmt_ms(p1b['median_diff_ms'])}\\,ms in the baseline "
    f"(relay slower in {100*p1b['share_relay_slower']:.0f}\\% of pairs) and {fmt_ms(p1h['median_diff_ms'])}\\,ms in the "
    f"hardened variant. " + (f"None of the {num(sum(r['n'] for r in S['handoff']))} handoff requests failed." if fails == 0 else f"{fails} of {num(sum(r['n']+r['fail'] for r in S['handoff']))} handoff requests failed."))
out.append(r"""\begin{figure}[t]\centering
\includegraphics[width=\linewidth]{fig_handoff.pdf}
\caption{Handoff latency by payload size. Bars show medians; whiskers extend to the 95th percentile.}
\label{fig:handoff}\end{figure}""")

crow = []
for V in ("baseline", "hardened"):
    for c in (1, 4, 16):
        d, r = conc(V, "direct", c), conc(V, "relay", c)
        crow.append(f"{V.capitalize() if c == 1 else ''} & {c} & {d['throughput']:.0f} & {r['throughput']:.0f} & "
                    f"{fmt_ms(d['p95'])} & {fmt_ms(r['p95'])}\\\\")
    crow.append(r"\addlinespace")
out.append(r"""\begin{table}[t]
\centering\small
\caption{Throughput (messages/s) and 95th-percentile request latency (ms) with concurrent senders; 400 messages of 1\,KB per cell.}
\label{tab:concurrency}
\begin{tabular}{llcccc}
\toprule
 & & \multicolumn{2}{c}{Throughput} & \multicolumn{2}{c}{p95 latency}\\
\cmidrule(lr){3-4}\cmidrule(lr){5-6}
Variant & Senders & Direct & Relay & Direct & Relay\\
\midrule
""" + "\n".join(crow[:-1]) + r"""
\bottomrule
\end{tabular}
\end{table}""")
out.append(
    f"Under concurrency (Table~\\ref{{tab:concurrency}}) relay throughput with 16 senders was "
    f"{c16b['throughput']:.0f} messages/s in the baseline and {c16h['throughput']:.0f} in the hardened variant "
    f"(hardening {tp_phrase(tp_change).replace('relay throughput at 16 concurrent senders ', 'it ')}). Senders shared the worker container's 0.5-CPU limit, and the relay had twice the "
    f"direct receiver's CPU allowance, so these figures compare the two relay variants rather than measure either "
    f"path's ceiling; with 16 senders the relay outpaced the direct route for that reason.")

drow = []
for V in ("baseline", "hardened"):
    for label, r in (("Direct", dlv(V, "direct")), ("Relay, poll 0.05\\,s", dlv(V, "relay", 0.05)),
                     ("Relay, poll 0.5\\,s", dlv(V, "relay", 0.5))):
        drow.append(f"{V.capitalize() if label == 'Direct' else ''} & {label} & {r['n']} & {fmt_ms(r['median'])} & "
                    f"{fmt_ms(r['p95'])}\\\\")
    drow.append(r"\addlinespace")
out.append(r"""\begin{table}[t]
\centering\small
\caption{End-to-end delivery time (ms) from sending to retrieval by the receiver; 200 messages at 10/s.}
\label{tab:delivery}
\begin{tabular}{llccc}
\toprule
Variant & Path & $n$ & Median & p95\\
\midrule
""" + "\n".join(drow[:-1]) + r"""
\bottomrule
\end{tabular}
\end{table}""")
out.append(
    f"End to end (Table~\\ref{{tab:delivery}}), delivery through the relay was dominated by the receiver's polling "
    f"interval: median {fmt_ms(d05b['median'])}\\,ms at the agents' 0.5\\,s interval and "
    f"{fmt_ms(dlv('baseline','relay',0.05)['median'])}\\,ms at 0.05\\,s, against "
    f"{fmt_ms(dd['median'])}\\,ms for a direct send.")

(HERE / "results_sections.tex").write_text("\n\n".join(out) + "\n")
print(json.dumps(macros, indent=1))
