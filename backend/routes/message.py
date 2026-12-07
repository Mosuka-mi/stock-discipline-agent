from fastapi import APIRouter, HTTPException

router = APIRouter()
class MessageIn(BaseModel):
    conversation_id: int
    role: str
    content: str
@router.post("/messages")
def add_message(m: MessageIn):
    with session() as s:
        row = Message(conversation_id=m.conversation_id, role=m.role, content=m.content)
        s.add(row)
        s.commit()
        return {"ok": True, "data": row.to_dict()}

@router.get("/messages")
def get_messages(conversation_id: int):
    with session() as s:
        row = s.query(Message).filter(Message.conversation_id == conversation_id).all()
        return {"ok": True, "data": [m.to_dict() for m in row]}
