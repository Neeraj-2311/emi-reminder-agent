import json
import os
import secrets
from datetime import timedelta
from pathlib import Path

import uvicorn
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from fastapi.staticfiles import StaticFiles
from livekit import api
from pydantic import BaseModel

from agent.state import Borrower, load_borrowers

STATIC_DIR = Path(__file__).resolve().parent / "static"
HOST = "127.0.0.1"
PORT = 8000
CALLER_IDENTITY = "borrower-web"
TOKEN_TTL = timedelta(minutes=15)
REQUIRED_ENV = ("LIVEKIT_URL", "LIVEKIT_API_KEY", "LIVEKIT_API_SECRET", "AGENT_NAME")

load_dotenv()
app = FastAPI(title="Lumen Finance call console")


class CallRequest(BaseModel):
    borrower_id: str


@app.get("/api/borrowers")
def list_borrowers() -> list[Borrower]:
    # The whole record, dob and phone_last4 included: the operator card shows them so the presenter can verify.
    return list(load_borrowers().values())


@app.post("/api/call")
def start_call(req: CallRequest) -> dict[str, str]:
    if req.borrower_id not in load_borrowers():
        raise HTTPException(404, f"Unknown borrower {req.borrower_id!r}.")
    missing = [name for name in REQUIRED_ENV if not os.getenv(name)]
    if missing:
        raise HTTPException(500, f"Server is missing {', '.join(missing)} in .env.")

    room = f"lumen-{req.borrower_id.lower()}-{secrets.token_hex(4)}"
    dispatch = api.RoomAgentDispatch(
        agent_name=os.environ["AGENT_NAME"],
        metadata=json.dumps({"borrower_id": req.borrower_id}),
    )
    token = (
        api.AccessToken(os.environ["LIVEKIT_API_KEY"], os.environ["LIVEKIT_API_SECRET"])
        .with_identity(CALLER_IDENTITY)
        .with_name("Borrower")
        .with_grants(api.VideoGrants(room_join=True, room=room))
        .with_room_config(api.RoomConfiguration(agents=[dispatch]))
        .with_ttl(TOKEN_TTL)
        .to_jwt()
    )
    return {"url": os.environ["LIVEKIT_URL"], "token": token, "room": room}


app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="static")

if __name__ == "__main__":
    uvicorn.run(app, host=HOST, port=PORT)
