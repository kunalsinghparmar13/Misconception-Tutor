# Sikora AI and Humex: redesigned interface

Run from this folder:

    python3 -m venv .venv && source .venv/bin/activate
    pip install -r requirements.txt
    AUTH_REQUIRED=0 PYTHONPATH=. python3 backend/api.py

Then open http://localhost:8000

* AUTH_REQUIRED=0 turns off the server-side sign-in check, for local use only. The pages still use Supabase sign-in.
* Tutor answers need a model server: set LLM_BACKEND_URL (see docs/DEPLOY_FREE.md).
* Model weights, checkpoints, evaluation files and tokenizers were left out of this copy. Take them from the GitHub repo if you run a model locally.
