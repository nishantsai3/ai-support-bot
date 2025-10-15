# import os
# import asyncio
# from fastapi import FastAPI, Depends, HTTPException, Request, BackgroundTasks, Form
# from fastapi.responses import HTMLResponse
# from fastapi.staticfiles import StaticFiles
# from pydantic import BaseModel
# from typing import Optional, List
# from db import engine, Base, get_db, AsyncSessionLocal
# from models import Session as SessionModel, Message as MessageModel
# from prompts import SYSTEM_PROMPT, ESCALATION_TEMPLATE
# from config import OPENAI_API_KEY, OPENAI_MODEL, MAX_CONTEXT_MESSAGES, ESCALATION_EMAIL, SMTP_HOST, SMTP_PORT, SMTP_USER, SMTP_PASS
# import openai
# from sqlalchemy import select, insert
# from sqlalchemy.ext.asyncio import AsyncSession
# from email.message import EmailMessage
# import aiosmtplib
# from jinja2 import Environment, FileSystemLoader

# openai.api_key = OPENAI_API_KEY

# app = FastAPI(title="AI Customer Support Bot")

# # create DB tables on startup
# @app.on_event("startup")
# async def startup():
#     async with engine.begin() as conn:
#         await conn.run_sync(Base.metadata.create_all)

# # mount a simple static folder for front-end if needed
# if not os.path.exists("static"):
#     os.makedirs("static")
# app.mount("/static", StaticFiles(directory="static"), name="static")

# # Pydantic models
# class ChatIn(BaseModel):
#     session_id: Optional[int]
#     user_id: Optional[str]
#     message: str

# class ChatOut(BaseModel):
#     session_id: int
#     reply: str
#     escalated: bool = False

# # Helper: get or create session
# async def get_or_create_session(db: AsyncSession, session_id: Optional[int], user_id: Optional[str]) -> SessionModel:
#     if session_id:
#         q = await db.execute(select(SessionModel).where(SessionModel.id == session_id))
#         s = q.scalars().first()
#         if s:
#             return s
#     # create new
#     new = SessionModel(user_id=user_id)
#     db.add(new)
#     await db.commit()
#     await db.refresh(new)
#     return new

# # Helper: fetch recent messages for context
# async def fetch_recent_messages(db: AsyncSession, session: SessionModel, limit: int = MAX_CONTEXT_MESSAGES):
#     q = await db.execute(
#         select(MessageModel).where(MessageModel.session_id == session.id).order_by(MessageModel.created_at.desc()).limit(limit)
#     )
#     msgs = q.scalars().all()
#     # return in chronological order
#     return list(reversed(msgs))

# # Store message
# async def store_message(db: AsyncSession, session: SessionModel, role: str, content: str):
#     msg = MessageModel(session_id=session.id, role=role, content=content)
#     db.add(msg)
#     await db.commit()
#     await db.refresh(msg)
#     return msg

# # Simple heuristic to detect uncertainty -> escalate
# def needs_escalation(assistant_text: str) -> bool:
#     low_certainty_markers = [
#         "i'm not sure", "i'm not certain", "i may be wrong", "i don't know", "i cannot confirm",
#         "unable to", "can't", "i'm unable", "not enough information", "recommend escalation"
#     ]
#     t = assistant_text.lower()
#     for m in low_certainty_markers:
#         if m in t:
#             return True
#     return False

# # Send escalation email (async)
# async def send_escalation_email(subject: str, body: str, to_email: str):
#     if not (SMTP_HOST and SMTP_USER and SMTP_PASS and to_email):
#         # SMTP not configured — skip
#         return False
#     msg = EmailMessage()
#     msg["From"] = SMTP_USER
#     msg["To"] = to_email
#     msg["Subject"] = subject
#     msg.set_content(body)
#     try:
#         await aiosmtplib.send(msg, hostname=SMTP_HOST, port=SMTP_PORT, username=SMTP_USER, password=SMTP_PASS, start_tls=True)
#         return True
#     except Exception as e:
#         print("SMTP send failed:", e)
#         return False

# # Build messages list for OpenAI (role-based)
# def build_openai_messages(recent_messages: List[MessageModel], user_message: str):
#     messages = [{"role": "system", "content": SYSTEM_PROMPT}]
#     for m in recent_messages:
#         messages.append({"role": m.role, "content": m.content})
#     messages.append({"role": "user", "content": user_message})
#     return messages

# # Main chat endpoint
# @app.post("/chat", response_model=ChatOut)
# async def chat(chat_in: ChatIn, background_tasks: BackgroundTasks):
#     async with AsyncSessionLocal() as db:
#         session = await get_or_create_session(db, chat_in.session_id, chat_in.user_id)
#         # store user message
#         await store_message(db, session, "user", chat_in.message)
#         recent = await fetch_recent_messages(db, session)

#         # Build OpenAI messages
#         openai_messages = build_openai_messages(recent, chat_in.message)

#         # Call OpenAI
#         try:
#             resp = await openai.ChatCompletion.acreate(
#                 model=OPENAI_MODEL,
#                 messages=openai_messages,
#                 max_tokens=512,
#                 temperature=0.2,
#                 n=1
#             )
#             assistant_text = resp.choices[0].message.content.strip()
#         except Exception as e:
#             # LLM call failed
#             assistant_text = "Sorry — I'm temporarily unable to respond due to an internal error. I've escalated this to human team."
#             # mark escalation
#             session.escalated = True
#             db.add(session)
#             await db.commit()
#             # optionally send email
#             if ESCALATION_EMAIL:
#                 body = ESCALATION_TEMPLATE.format(session_id=session.id, user_id=chat_in.user_id or "N/A", recent="\n".join([f"{m.role}: {m.content}" for m in recent]))
#                 background_tasks.add_task(send_escalation_email, f"Escalation: LLM failure for session {session.id}", body, ESCALATION_EMAIL)
#             await store_message(db, session, "assistant", assistant_text)
#             return ChatOut(session_id=session.id, reply=assistant_text, escalated=True)

#         # store assistant reply
#         await store_message(db, session, "assistant", assistant_text)

#         # Decide escalation based on reply text
#         escalated = False
#         if needs_escalation(assistant_text):
#             session.escalated = True
#             db.add(session)
#             await db.commit()
#             escalated = True
#             # queue email to human ops (non-blocking)
#             if ESCALATION_EMAIL:
#                 recent_text = "\n".join([f"{m.role}: {m.content}" for m in recent] + [f"user: {chat_in.message}", f"assistant: {assistant_text}"])
#                 body = ESCALATION_TEMPLATE.format(session_id=session.id, user_id=chat_in.user_id or "N/A", recent=recent_text)
#                 background_tasks.add_task(send_escalation_email, f"Escalation: user needs human support (session {session.id})", body, ESCALATION_EMAIL)

#         return ChatOut(session_id=session.id, reply=assistant_text, escalated=escalated)

# # Simple session listing
# @app.get("/sessions")
# async def list_sessions(limit: int = 20):
#     async with AsyncSessionLocal() as db:
#         q = await db.execute(select(SessionModel).order_by(SessionModel.created_at.desc()).limit(limit))
#         sessions = q.scalars().all()
#         return [{"id": s.id, "user_id": s.user_id, "created_at": s.created_at, "escalated": s.escalated} for s in sessions]

# # Get conversation by session
# @app.get("/sessions/{session_id}")
# async def get_session(session_id: int):
#     async with AsyncSessionLocal() as db:
#         q = await db.execute(select(SessionModel).where(SessionModel.id == session_id))
#         s = q.scalars().first()
#         if not s:
#             raise HTTPException(status_code=404, detail="Session not found")
#         q2 = await db.execute(select(MessageModel).where(MessageModel.session_id == session_id).order_by(MessageModel.created_at))
#         messages = q2.scalars().all()
#         return {"id": s.id, "user_id": s.user_id, "messages": [{"role": m.role, "content": m.content, "created_at": m.created_at} for m in messages], "escalated": s.escalated}

# # Manual escalate endpoint
# @app.post("/escalate/{session_id}")
# async def escalate_session(session_id: int):
#     async with AsyncSessionLocal() as db:
#         q = await db.execute(select(SessionModel).where(SessionModel.id == session_id))
#         s = q.scalars().first()
#         if not s:
#             raise HTTPException(status_code=404, detail="Session not found")
#         s.escalated = True
#         db.add(s)
#         await db.commit()
#         # get recent messages
#         q2 = await db.execute(select(MessageModel).where(MessageModel.session_id == session_id).order_by(MessageModel.created_at))
#         messages = q2.scalars().all()
#         if ESCALATION_EMAIL:
#             body = ESCALATION_TEMPLATE.format(session_id=s.id, user_id=s.user_id or "N/A", recent="\n".join([f"{m.role}: {m.content}" for m in messages]))
#             await send_escalation_email(f"Manual escalation for session {s.id}", body, ESCALATION_EMAIL)
#         return {"status": "escalated", "session_id": s.id}

# # Simple health check / UI
# @app.get("/", response_class=HTMLResponse)
# async def homepage():
#     env = Environment(loader=FileSystemLoader("static"))
#     tpl = env.from_string("""
#     <!doctype html>
#     <html>
#     <head><meta charset="utf-8"><title>AI Support Demo</title></head>
#     <body>
#       <h2>AI Customer Support Demo</h2>
#       <div>
#         <label>User ID: <input id="user_id" value="demo_user"/></label>
#       </div>
#       <div style="margin-top:8px;">
#         <textarea id="message" rows="4" cols="60" placeholder="Type customer question..."></textarea>
#       </div>
#       <div style="margin-top:8px;">
#         <button onclick="send()">Send</button>
#       </div>
#       <pre id="out"></pre>
#     <script>
#     let sessionId = null;
#     async function send(){
#       const msg = document.getElementById("message").value;
#       const user_id = document.getElementById("user_id").value;
#       const res = await fetch('/chat', {
#         method: 'POST',
#         headers: {'Content-Type':'application/json'},
#         body: JSON.stringify({session_id: sessionId, user_id, message: msg})
#       });
#       const data = await res.json();
#       sessionId = data.session_id;
#       document.getElementById("out").textContent += "\\nUser: " + msg + "\\nAssistant: " + data.reply + "\\n---\\n";
#       if (data.escalated) document.getElementById("out").textContent += "[ESCALATED TO HUMAN]\\n";
#       document.getElementById("message").value = "";
#     }
#     </script>
#     </body>
#     </html>
#     """)
#     return tpl.render()



import os
import asyncio
from fastapi import FastAPI, Depends, HTTPException, Request, BackgroundTasks, Form
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from typing import Optional, List
from db import engine, Base, get_db, AsyncSessionLocal
from models import Session as SessionModel, Message as MessageModel
from prompts import SYSTEM_PROMPT, ESCALATION_TEMPLATE
from config import MAX_CONTEXT_MESSAGES, ESCALATION_EMAIL, SMTP_HOST, SMTP_PORT, SMTP_USER, SMTP_PASS
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from email.message import EmailMessage
import aiosmtplib
from jinja2 import Environment, FileSystemLoader
from google import genai
from dotenv import load_dotenv


load_dotenv()
# ----------------------
# Load environment
# ----------------------
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")
if not GEMINI_API_KEY:
    raise RuntimeError("❌ GEMINI_API_KEY not found in environment variables.")

# Initialize Gemini
client = genai.Client(api_key=GEMINI_API_KEY)

# ----------------------
# FastAPI app
# ----------------------
app = FastAPI(title="AI Customer Support Bot")

# create DB tables on startup
@app.on_event("startup")
async def startup():
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

# mount static folder
if not os.path.exists("static"):
    os.makedirs("static")
app.mount("/static", StaticFiles(directory="static"), name="static")

# ----------------------
# Pydantic models
# ----------------------
class ChatIn(BaseModel):
    session_id: Optional[int]
    user_id: Optional[str]
    message: str

class ChatOut(BaseModel):
    session_id: int
    reply: str
    escalated: bool = False

# ----------------------
# Helper functions
# ----------------------
async def get_or_create_session(db: AsyncSession, session_id: Optional[int], user_id: Optional[str]) -> SessionModel:
    if session_id:
        q = await db.execute(select(SessionModel).where(SessionModel.id == session_id))
        s = q.scalars().first()
        if s:
            return s
    # create new session
    new = SessionModel(user_id=user_id)
    db.add(new)
    await db.commit()
    await db.refresh(new)
    return new

async def fetch_recent_messages(db: AsyncSession, session: SessionModel, limit: int = MAX_CONTEXT_MESSAGES):
    q = await db.execute(
        select(MessageModel).where(MessageModel.session_id == session.id)
        .order_by(MessageModel.created_at.desc()).limit(limit)
    )
    msgs = q.scalars().all()
    return list(reversed(msgs))

async def store_message(db: AsyncSession, session: SessionModel, role: str, content: str):
    msg = MessageModel(session_id=session.id, role=role, content=content)
    db.add(msg)
    await db.commit()
    await db.refresh(msg)
    return msg

def needs_escalation(assistant_text: str) -> bool:
    low_certainty_markers = [
        "i'm not sure", "i'm not certain", "i may be wrong", "i don't know", "i cannot confirm",
        "unable to", "can't", "i'm unable", "not enough information", "recommend escalation"
    ]
    t = assistant_text.lower()
    return any(m in t for m in low_certainty_markers)

async def send_escalation_email(subject: str, body: str, to_email: str):
    if not (SMTP_HOST and SMTP_USER and SMTP_PASS and to_email):
        return False
    msg = EmailMessage()
    msg["From"] = SMTP_USER
    msg["To"] = to_email
    msg["Subject"] = subject
    msg.set_content(body)
    try:
        await aiosmtplib.send(msg, hostname=SMTP_HOST, port=SMTP_PORT, username=SMTP_USER, password=SMTP_PASS, start_tls=True)
        return True
    except Exception as e:
        print("SMTP send failed:", e)
        return False

# ----------------------
# Main chat endpoint
# ----------------------
@app.post("/chat", response_model=ChatOut)
async def chat(chat_in: ChatIn, background_tasks: BackgroundTasks):
    async with AsyncSessionLocal() as db:
        session = await get_or_create_session(db, chat_in.session_id, chat_in.user_id)
        await store_message(db, session, "user", chat_in.message)
        recent = await fetch_recent_messages(db, session)

        system_prompt = SYSTEM_PROMPT
        user_prompt = chat_in.message

        try:
            # ----------------------------
            # Gemini call (streaming)
            # ----------------------------
            response_stream = client.models.generate_content_stream(
                model="gemini-2.0-flash",
                contents=f"{system_prompt}\n\n{user_prompt}"
            )

            content = ""
            for chunk in response_stream:
                if hasattr(chunk, "text") and chunk.text:
                    content += chunk.text

            assistant_text = content.strip() if content.strip() else "I'm sorry, I couldn't generate a response."

        except Exception as e:
            assistant_text = (
                "Sorry — I'm temporarily unable to respond due to an internal error. "
                "I've escalated this to the human support team."
            )
            session.escalated = True
            db.add(session)
            await db.commit()
            if ESCALATION_EMAIL:
                body = "\n".join([f"{m.role}: {m.content}" for m in recent])
                background_tasks.add_task(
                    send_escalation_email,
                    f"Escalation: Gemini failure for session {session.id}",
                    body,
                    ESCALATION_EMAIL
                )
            await store_message(db, session, "assistant", assistant_text)
            return ChatOut(session_id=session.id, reply=assistant_text, escalated=True)

        # store assistant reply
        await store_message(db, session, "assistant", assistant_text)

        # check escalation heuristics
        escalated = False
        if needs_escalation(assistant_text):
            session.escalated = True
            db.add(session)
            await db.commit()
            escalated = True
            if ESCALATION_EMAIL:
                recent_text = "\n".join([f"{m.role}: {m.content}" for m in recent] + [f"user: {chat_in.message}", f"assistant: {assistant_text}"])
                background_tasks.add_task(
                    send_escalation_email,
                    f"Escalation: user needs human support (session {session.id})",
                    recent_text,
                    ESCALATION_EMAIL
                )

        return ChatOut(session_id=session.id, reply=assistant_text, escalated=escalated)

# ----------------------
# Session listing and retrieval
# ----------------------
@app.get("/sessions")
async def list_sessions(limit: int = 20):
    async with AsyncSessionLocal() as db:
        q = await db.execute(select(SessionModel).order_by(SessionModel.created_at.desc()).limit(limit))
        sessions = q.scalars().all()
        return [{"id": s.id, "user_id": s.user_id, "created_at": s.created_at, "escalated": s.escalated} for s in sessions]

@app.get("/sessions/{session_id}")
async def get_session(session_id: int):
    async with AsyncSessionLocal() as db:
        q = await db.execute(select(SessionModel).where(SessionModel.id == session_id))
        s = q.scalars().first()
        if not s:
            raise HTTPException(status_code=404, detail="Session not found")
        q2 = await db.execute(select(MessageModel).where(MessageModel.session_id == session_id).order_by(MessageModel.created_at))
        messages = q2.scalars().all()
        return {
            "id": s.id,
            "user_id": s.user_id,
            "messages": [{"role": m.role, "content": m.content, "created_at": m.created_at} for m in messages],
            "escalated": s.escalated
        }

# Manual escalation
@app.post("/escalate/{session_id}")
async def escalate_session(session_id: int):
    async with AsyncSessionLocal() as db:
        q = await db.execute(select(SessionModel).where(SessionModel.id == session_id))
        s = q.scalars().first()
        if not s:
            raise HTTPException(status_code=404, detail="Session not found")
        s.escalated = True
        db.add(s)
        await db.commit()
        q2 = await db.execute(select(MessageModel).where(MessageModel.session_id == session_id).order_by(MessageModel.created_at))
        messages = q2.scalars().all()
        if ESCALATION_EMAIL:
            body = "\n".join([f"{m.role}: {m.content}" for m in messages])
            await send_escalation_email(f"Manual escalation for session {s.id}", body, ESCALATION_EMAIL)
        return {"status": "escalated", "session_id": s.id}

# ----------------------
# Health & UI
# ----------------------
@app.get("/", response_class=HTMLResponse)
async def homepage():
    env = Environment(loader=FileSystemLoader("static"))
    tpl = env.from_string("""
    <!doctype html>
    <html>
    <head><meta charset="utf-8"><title>AI Support Demo</title></head>
    <body>
      <h2>AI Customer Support Demo</h2>
      <div>
        <label>User ID: <input id="user_id" value="demo_user"/></label>
      </div>
      <div style="margin-top:8px;">
        <textarea id="message" rows="4" cols="60" placeholder="Type customer question..."></textarea>
      </div>
      <div style="margin-top:8px;">
        <button onclick="send()">Send</button>
      </div>
      <pre id="out"></pre>
    <script>
    let sessionId = null;
    async function send(){
      const msg = document.getElementById("message").value;
      const user_id = document.getElementById("user_id").value;
      const res = await fetch('/chat', {
        method: 'POST',
        headers: {'Content-Type':'application/json'},
        body: JSON.stringify({session_id: sessionId, user_id, message: msg})
      });
      const data = await res.json();
      sessionId = data.session_id;
      document.getElementById("out").textContent += "\\nUser: " + msg + "\\nAssistant: " + data.reply + "\\n---\\n";
      if (data.escalated) document.getElementById("out").textContent += "[ESCALATED TO HUMAN]\\n";
      document.getElementById("message").value = "";
    }
    </script>
    </body>
    </html>
    """)
    return tpl.render()
