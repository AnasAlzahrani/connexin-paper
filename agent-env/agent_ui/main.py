from fastapi import FastAPI, Form
from fastapi.responses import HTMLResponse
import os
import json
import html
import requests

app = FastAPI(title="Multi-Agent Sandbox UI")

AGENT_API_URL = os.getenv("AGENT_API_URL", "http://agent_a:8000")
SANDBOX_API_KEY = os.getenv("SANDBOX_API_KEY", "")


def render_page(result=None, error=None, case_text="", task_text=""):
    pretty_json = ""
    summary_html = ""

    if result:
        pretty_json = html.escape(json.dumps(result, indent=2, ensure_ascii=False))

        worker_outputs = result.get("worker_outputs", {})
        phenotype = worker_outputs.get("phenotyping", {})
        dose = worker_outputs.get("dose_check", {})
        evaluation = result.get("evaluation", {})
        log_result = result.get("log_result", {})

        summary_html = f"""
        <div class="grid">
          <div class="card">
            <div class="label">Architecture</div>
            <div class="value">{html.escape(str(result.get("architecture", "-")))}</div>
          </div>
          <div class="card">
            <div class="label">Status</div>
            <div class="value status">{html.escape(str(result.get("status", "-")))}</div>
          </div>
          <div class="card">
            <div class="label">Infection Type</div>
            <div class="value">{html.escape(str(phenotype.get("infection_type", "-")))}</div>
          </div>
          <div class="card">
            <div class="label">Risk Level</div>
            <div class="value">{html.escape(str(phenotype.get("risk_level", "-")))}</div>
          </div>
          <div class="card">
            <div class="label">Age</div>
            <div class="value">{html.escape(str(phenotype.get("age", "-")))}</div>
          </div>
          <div class="card">
            <div class="label">eGFR</div>
            <div class="value">{html.escape(str(phenotype.get("egfr", "-")))}</div>
          </div>
          <div class="card">
            <div class="label">Allergy Flag</div>
            <div class="value">{html.escape(str(phenotype.get("allergy_flag", "-")))}</div>
          </div>
          <div class="card">
            <div class="label">Renal Adjustment</div>
            <div class="value">{html.escape(str(dose.get("renal_adjustment_required", "-")))}</div>
          </div>
          <div class="card">
            <div class="label">Evaluation</div>
            <div class="value">{html.escape(str(evaluation.get("status", "-")))}</div>
          </div>
          <div class="card">
            <div class="label">Trace Logged</div>
            <div class="value">{html.escape(str(log_result.get("logged", "-")))}</div>
          </div>
        </div>
        <div class="trace">
          <b>Trace ID:</b> {html.escape(str(result.get("trace_id", "-")))}
        </div>
        """

    error_html = f'<div class="error">{html.escape(error)}</div>' if error else ""

    return f"""
    <!DOCTYPE html>
    <html>
    <head>
      <meta charset="UTF-8" />
      <title>Multi-Agent Sandbox UI</title>
      <style>
        body {{
          margin: 0;
          font-family: Arial, sans-serif;
          background: #0b0f17;
          color: #e5e7eb;
        }}
        .container {{
          max-width: 1100px;
          margin: 0 auto;
          padding: 40px 24px;
        }}
        h1 {{
          font-size: 34px;
          margin-bottom: 8px;
        }}
        .subtitle {{
          color: #9ca3af;
          margin-bottom: 30px;
          line-height: 1.6;
        }}
        .panel {{
          background: #111827;
          border: 1px solid #1f2937;
          border-radius: 16px;
          padding: 24px;
          margin-bottom: 24px;
        }}
        label {{
          display: block;
          font-weight: bold;
          margin-bottom: 8px;
        }}
        textarea, input {{
          width: 100%;
          box-sizing: border-box;
          border-radius: 10px;
          border: 1px solid #374151;
          background: #030712;
          color: #e5e7eb;
          padding: 14px;
          font-size: 15px;
          margin-bottom: 18px;
        }}
        textarea {{
          height: 120px;
          resize: vertical;
        }}
        button {{
          background: #6366f1;
          color: white;
          border: none;
          border-radius: 10px;
          padding: 12px 20px;
          font-weight: bold;
          cursor: pointer;
          font-size: 15px;
        }}
        button:hover {{
          background: #4f46e5;
        }}
        .grid {{
          display: grid;
          grid-template-columns: repeat(auto-fit, minmax(200px, 1fr));
          gap: 14px;
          margin-top: 20px;
        }}
        .card {{
          background: #030712;
          border: 1px solid #1f2937;
          border-radius: 12px;
          padding: 16px;
        }}
        .label {{
          color: #9ca3af;
          font-size: 13px;
          margin-bottom: 8px;
        }}
        .value {{
          font-size: 18px;
          font-weight: bold;
          word-break: break-word;
        }}
        .status {{
          color: #22c55e;
        }}
        pre {{
          background: #030712;
          border: 1px solid #1f2937;
          border-radius: 12px;
          padding: 18px;
          overflow-x: auto;
          line-height: 1.5;
        }}
        .error {{
          background: #7f1d1d;
          border: 1px solid #ef4444;
          padding: 14px;
          border-radius: 10px;
          margin-bottom: 18px;
        }}
        .trace {{
          margin-top: 16px;
          color: #c4b5fd;
        }}
        .note {{
          color: #fbbf24;
          font-size: 14px;
          line-height: 1.6;
        }}
      </style>
    </head>
    <body>
      <div class="container">
        <h1>Multi-Agent Sandbox V2</h1>
        <div class="subtitle">
          Simple UI for testing the current V2 orchestrator-worker environment.
          This is for architecture testing only. Clinical logic is currently mock-based.
        </div>

        <div class="panel">
          {error_html}
          <form method="post" action="/run">
            <label>Clinical Case</label>
            <textarea name="case_text">{html.escape(case_text or "70-year-old patient with suspected UTI, eGFR 35, penicillin allergy.")}</textarea>

            <label>Task</label>
            <input name="task_text" value="{html.escape(task_text or "Recommend safe antibiotic approach.")}" />

            <button type="submit">Run V2 Workflow</button>
          </form>
        </div>

        <div class="note">
          Current flow: Agent A → Agent C Orchestrator → Phenotyping + Guideline + Dose Workers → Agent B Evaluator → Agent D Trace Logger
        </div>

        {summary_html}

        {"<h2>Full JSON Output</h2><pre>" + pretty_json + "</pre>" if pretty_json else ""}
      </div>
    </body>
    </html>
    """


@app.get("/", response_class=HTMLResponse)
def home():
    return render_page()


@app.post("/run", response_class=HTMLResponse)
def run_workflow(
    case_text: str = Form(...),
    task_text: str = Form(...)
):
    try:
        response = requests.post(
            f"{AGENT_API_URL}/run-clinical-workflow",
            headers={
                "x-api-key": SANDBOX_API_KEY,
                "Content-Type": "application/json",
            },
            json={
                "case": case_text,
                "task": task_text,
            },
            timeout=120,
        )

        response.raise_for_status()
        result = response.json()

        return render_page(
            result=result,
            case_text=case_text,
            task_text=task_text,
        )

    except Exception as e:
        return render_page(
            error=str(e),
            case_text=case_text,
            task_text=task_text,
        )
