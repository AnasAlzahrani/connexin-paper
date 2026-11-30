from fastapi import FastAPI
from pydantic import BaseModel
import re

app = FastAPI(title="Phenotyping Worker")

class PhenotypeRequest(BaseModel):
    case: str
    task: str | None = None

@app.get("/health")
def health():
    return {"agent": "phenotyping", "status": "online"}

@app.post("/phenotype")
def phenotype(req: PhenotypeRequest):
    text = req.case.lower()

    if "uti" in text or "urinary" in text:
        infection_type = "UTI"
    elif "urti" in text or "upper respiratory" in text:
        infection_type = "URTI"
    elif "lrti" in text or "lower respiratory" in text or "pneumonia" in text:
        infection_type = "LRTI"
    else:
        infection_type = "unclear"

    age_match = re.search(r"(\d+)[-\s]*year", text)
    age = int(age_match.group(1)) if age_match else None

    egfr_match = re.search(r"egfr\s*[:=]?\s*(\d+)", text)
    egfr = int(egfr_match.group(1)) if egfr_match else None

    allergy_flag = "allergy" in text or "allergic" in text

    risk_level = "low"
    if age and age >= 65:
        risk_level = "moderate"
    if egfr and egfr < 45:
        risk_level = "high"

    return {
        "worker": "phenotyping",
        "infection_type": infection_type,
        "age": age,
        "egfr": egfr,
        "allergy_flag": allergy_flag,
        "risk_level": risk_level,
        "status": "completed"
    }
