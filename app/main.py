from fastapi import FastAPI

app = FastAPI(title="Car Yard Survey")


@app.get("/health")
def health():
    return {"status": "ok"}
