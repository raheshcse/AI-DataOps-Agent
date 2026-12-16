"""The central, server-side AI Assistant (Phase 10.1).

One implementation of intent understanding, redaction, egress control, usage metering, conversation storage and response building,
reachable through ``/api/v1/assistant/conversations`` by the Streamlit dashboard today and the React frontend later. The model can only
return a closed set of intents; every answer is built from backend data, never from model text.
"""
