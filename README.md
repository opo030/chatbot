# Student Counseling Chatbot

OpenRouter API and Streamlit based student counseling chatbot.

## Local execution

Windows에서는 `run_streamlit.bat`를 실행하면 됩니다.

```bash
pip install -r requirements.txt
streamlit run app.py
```

Create `.streamlit/secrets.toml` locally:

```toml
OPENROUTER_API_KEY = "sk-or-v1-your-api-key"
OPENROUTER_MODEL = "openrouter/free"
OPENROUTER_SITE_URL = "http://localhost:8501"
```

## Features

- Student number and name based profiles
- SQLite profile and counseling history
- OpenRouter streaming responses
- Legacy JSON profile and history migration
- Counseling history text download
- Pink, blue, green, purple, sunset, and rainbow themes
- Light and dark modes
- Quick consultation prompts

## Streamlit Community Cloud deployment

1. Push this project to GitHub.
2. Open Streamlit Community Cloud and select the repository.
3. Set the main file to `app.py`.
4. Add these values in **Advanced settings > Secrets**:

```toml
OPENROUTER_API_KEY = "sk-or-v1-your-api-key"
OPENROUTER_MODEL = "openrouter/free"
OPENROUTER_SITE_URL = "https://your-app-name.streamlit.app"
```

5. Deploy the app.

The SQLite database in Streamlit Community Cloud is tied to the app container and may be reset when the app restarts or is updated. For permanent cross-session storage, connect a hosted database such as PostgreSQL and replace the SQLite functions in `app.py`.
