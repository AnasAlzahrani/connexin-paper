from fastapi import FastAPI
from pydantic import BaseModel

app = FastAPI(title="Dose Check Worker")

class DoseRequest(BaseModel):
    case: str
    infection_type: str
    egfr: int | None = None
    allergy_flag: bool = False
    task: str | None = None

@app.get("/health")
def health():
    return {"agent": "dose_check", "status": "online"}

@app.post("/dose-check")
def dose_check(req: DoseRequest):
    renal_adjustment_required = False
    renal_note = "No eGFR value found; renal dosing cannot be confirmed."

    if req.egfr is not None:
        if req.egfr < 60:
            renal_adjustment_required = True
            renal_note = f"eGFR is {req.egfr}; renal dose adjustment or renal-safe option should be considered."
        else:
            renal_note = f"eGFR is {req.egfr}; no renal adjustment flag from this mock rule."

    allergy_note = "Allergy flag detected; avoid related antibiotics until allergy type is clarified." if req.allergy_flag else "No allergy flag detected."

    return {
        "worker": "dose_check",
        "infection_type": req.infection_type,
        "renal_adjustment_required": renal_adjustment_required,
        "allergy_flag": req.allergy_flag,
        "renal_note": renal_note,
        "allergy_note": allergy_note,
        "status": "completed"
    }
