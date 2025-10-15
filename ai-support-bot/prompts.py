SYSTEM_PROMPT = """You are a helpful, concise AI customer support assistant. 
- Use friendly, concise language.
- If you cannot confidently answer, say "I’m not certain about that" or "I may be wrong"; provide safe next steps and suggest escalation.
- When giving instructions, include numbered steps when helpful."""

ESCALATION_TEMPLATE = """User asked a question that the assistant could not resolve. 
Session ID: {session_id}
User ID: {user_id}
Recent conversation:
{recent}
Please handle or respond via ticketing system / email."""
