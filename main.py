import os
import base64
import requests
import httpx
import torch
import numpy as np

from fastapi import FastAPI, HTTPException, Depends, Request
from fastapi.responses import JSONResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from pydantic import BaseModel
from typing import List, Dict

from transformers import AutoTokenizer, AutoModelForSequenceClassification
from cryptography.hazmat.primitives import padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

app = FastAPI(title="Medicare Analyzer Backend with Apollo Chat", version="1.0")

PASSWORD_FILE = os.getenv("PASSWORD_FILE", "password.txt")
AES_KEY_FILE = os.getenv("AES_KEY_FILE", "aes_key.bin")
THRESHOLD = float(os.getenv("THRESHOLD", "0.5"))
DEVICE = torch.device("cuda" if torch.cuda.is_available() else "cpu")
APOLLO_URL = os.getenv("APOLLO_URL", "http://localhost:8001/api/chat")

# HTTP Basic scheme
security = HTTPBasic()

# ------------------------------
# Load ClinicalBERT Model
# ------------------------------

MODEL_ID = "emilyalsentzer/Bio_ClinicalBERT"
tokenizer = AutoTokenizer.from_pretrained(MODEL_ID)

model = AutoModelForSequenceClassification.from_pretrained(
    MODEL_ID,
    problem_type="multi_label_classification",
    num_labels=5  # Adjust as needed
).to(DEVICE)
model.eval()

# Optional Semantic Embeddings (disabled by default)
ENABLE_SBERT = os.getenv("ENABLE_SBERT", "0") == "1"
if ENABLE_SBERT:
    from sentence_transformers import SentenceTransformer
    sbert_model = SentenceTransformer("sentence-transformers/all-mpnet-base-v2")

# ------------------------------
# Load/Generate AES Key
# ------------------------------

if os.path.exists(AES_KEY_FILE):
    with open(AES_KEY_FILE, "rb") as f:
        SECRET_KEY = f.read()
else:
    SECRET_KEY = os.urandom(32)
    with open(AES_KEY_FILE, "wb") as f:
        f.write(SECRET_KEY)


# ------------------------------
# Authentication
# ------------------------------

def get_password():
    if not os.path.exists(PASSWORD_FILE):
        with open(PASSWORD_FILE, "w") as f:
            f.write("a")  # default password
    with open(PASSWORD_FILE) as f:
        return f.read().strip()


def verify(credentials: HTTPBasicCredentials = Depends(security)):
    pwd = get_password()
    if credentials.username != "admin" or credentials.password != pwd:
        raise HTTPException(status_code=401, detail="Unauthorized")
    return credentials


# ------------------------------
# AES Decryption
# ------------------------------

def decrypt_payload(data_b64: str):
    data = base64.b64decode(data_b64)
    iv = data[:16]
    cipher = Cipher(algorithms.AES(SECRET_KEY), modes.CBC(iv))
    decryptor = cipher.decryptor()
    padded = decryptor.update(data[16:]) + decryptor.finalize()
    unpadder = padding.PKCS7(algorithms.AES.block_size).unpadder()
    unpadded = unpadder.update(padded) + unpadder.finalize()
    return unpadded.decode()


# ------------------------------
# Pydantic Models
# ------------------------------

class AnalyzeRequest(BaseModel):
    encrypted_note_text: List[str]


class PredictionResult(BaseModel):
    predictions: Dict[str, float]
    binary_labels: Dict[str, int]


class AnalyzeResponse(BaseModel):
    results: List[PredictionResult]


# ------------------------------
# /analyze Endpoint
# ------------------------------

@app.post("/analyze", response_model=AnalyzeResponse)
def analyze(req: AnalyzeRequest, credentials: HTTPBasicCredentials = Depends(verify)):
    if not req.encrypted_note_text or not all(isinstance(t, str) and t.strip() for t in req.encrypted_note_text):
        raise HTTPException(status_code=400, detail="Invalid input")
    try:
        texts = [decrypt_payload(enc) for enc in req.encrypted_note_text]
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Decryption failed: {str(e)}")

    encoding = tokenizer(
        texts,
        padding=True,
        truncation=True,
        max_length=512,
        return_tensors="pt"
    )
    encoding = {k: v.to(DEVICE) for k, v in encoding.items()}

    with torch.no_grad():
        outputs = model(**encoding)
        logits = outputs.logits.cpu()
        probs = torch.sigmoid(logits).numpy()

    if hasattr(model.config, "id2label") and model.config.id2label:
        label_map = model.config.id2label
    else:
        num_labels = getattr(model.config, "num_labels", probs.shape[1])
        label_map = {i: f"label_{i}" for i in range(num_labels)}

    results = []
    for prob in probs:
        binary = (prob > THRESHOLD).astype(int)
        results.append(
            PredictionResult(
                predictions={label_map[i]: float(prob[i]) for i in range(len(prob))},
                binary_labels={label_map[i]: int(binary[i]) for i in range(len(binary))}
            )
        )

    return AnalyzeResponse(results=results)


# ------------------------------
# /chat Endpoint
# ------------------------------

@app.post("/chat")
async def chat(request: Request, credentials: HTTPBasicCredentials = Depends(verify)):
    try:
        data = await request.json()
        user_input = data.get("input")
        if not user_input:
            return JSONResponse({"error": "Empty input"}, status_code=400)
        async with httpx.AsyncClient(timeout=60.0) as client:
            resp = await client.post(APOLLO_URL, json={"input": user_input})
        resp.raise_for_status()
        ai_reply = resp.json().get("response") or resp.json().get("reply") or "[No response]"
        return {"response": ai_reply}
    except httpx.RequestError as e:
        return JSONResponse({"error": f"Apollo server error: {str(e)}"}, status_code=500)
    except Exception as ex:
        return JSONResponse({"error": f"Unexpected error: {str(ex)}"}, status_code=500)


# ------------------------------
# /change_password Endpoint
# ------------------------------

@app.post("/change_password")
def change_password(new_password: str, credentials: HTTPBasicCredentials = Depends(verify)):
    with open(PASSWORD_FILE, "w") as f:
        f.write(new_password)
    return {"message": "Password updated"}


# ------------------------------
# /health Endpoint
# ------------------------------

@app.get("/health")
def health():
    if hasattr(model.config, "id2label") and model.config.id2label:
        labels = list(model.config.id2label.values())
    else:
        num_labels = getattr(model.config, "num_labels", 2)
        labels = [f"label_{i}" for i in range(num_labels)]
    aes_key_b64 = base64.b64encode(SECRET_KEY).decode()
    return {
        "status": "ok",
        "device": str(DEVICE),
        "labels": labels,
        "aes_key_b64": aes_key_b64,
    }


if __name__ == "__main__":
    import uvicorn
    host = os.getenv("HOST", "0.0.0.0")
    port = int(os.getenv("PORT", "8000"))
    reload = os.getenv("RELOAD", "0") == "1"
    uvicorn.run("main:app", host=host, port=port, reload=reload)
