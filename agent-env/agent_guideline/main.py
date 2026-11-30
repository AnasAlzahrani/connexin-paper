from fastapi import FastAPI
from pydantic import BaseModel

app = FastAPI(title="Guideline Lookup Worker")

class GuidelineRequest(BaseModel):
    case: str
    infection_type: str
    task: str | None = None

@app.get("/health")
def health():
    return {"agent": "guideline_lookup", "status": "online"}

@app.post("/guideline")
def guideline(req: GuidelineRequest):
    infection = req.infection_type.upper()

    mock_guidelines = {
        "UTI": {
            "recommendation": "Use local UTI guideline placeholder. Check allergy, renal function, and local resistance pattern before final antibiotic choice.",
            "required_checks": ["allergy", "renal_function", "local_resistance", "pregnancy_status_if_applicable"]
        },
        "URTI": {
            "recommendation": "Most URTI cases are viral. Avoid antibiotics unless bacterial features or high-risk criteria are present.",
            "required_checks": ["red_flags", "duration", "bacterial_features"]
        },
        "LRTI": {
            "recommendation": "Assess severity, oxygen saturation, comorbidities, and pneumonia risk before antibiotic selection.",
            "required_checks": ["severity", "oxygen_saturation", "comorbidities", "pneumonia_risk"]
        },
        "UNCLEAR": {
            "recommendation": "Infection type is unclear. More clinical information is required before recommendation.",
            "required_checks": ["clarify_symptoms", "vitals", "duration", "exam_findings"]
        }
    }

    selected = mock_guidelines.get(infection, mock_guidelines["UNCLEAR"])

    return {
        "worker": "guideline_lookup",
        "infection_type": infection,
        "source": "mock_guideline_v1",
        "recommendation": selected["recommendation"],
        "required_checks": selected["required_checks"],
        "status": "completed"
    }
