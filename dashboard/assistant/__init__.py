"""The DataOps Assistant service (Phase 8.2 to 8.4): optional language-model help around the deterministic chat.

The package sits between the Streamlit chat and the existing ``chat_engine``. It never fetches data itself and never calls an
endpoint: the model may classify a message into the existing intent catalogue and explain data the engine already returned.
Everything else (permissions, data, governance) stays in the backend. With the model switched off, or failing, the
deterministic experience of Phase 7.8 is what the user gets.
"""
