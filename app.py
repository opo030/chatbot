import json
import os
import sqlite3
import sys
from datetime import datetime

import requests
import streamlit as st


DB_FILE = "student_counsel.db"
OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
DEFAULT_MODEL = "openrouter/free"


def get_secret(name, default=""):
    try:
        return st.secrets[name]
    except Exception:
        return os.getenv(name, default)


def connect_db():
    return sqlite3.connect(DB_FILE)


def init_db():
    with connect_db() as db:
        db.execute(
            """
            CREATE TABLE IF NOT EXISTS profiles (
                student_id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                major TEXT DEFAULT '',
                strength TEXT DEFAULT '',
                activities TEXT DEFAULT '',
                concern TEXT DEFAULT '',
                updated_at TEXT
            )
            """
        )
        db.execute(
            """
            CREATE TABLE IF NOT EXISTS messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                student_id TEXT NOT NULL,
                role TEXT NOT NULL CHECK(role IN ('user', 'assistant')),
                content TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )
        db.execute(
            "CREATE INDEX IF NOT EXISTS idx_messages_student ON messages(student_id, id)"
        )


def migrate_legacy_data():
    profiles = {}
    histories = {}

    if os.path.exists("student_profile.json"):
        try:
            with open("student_profile.json", "r", encoding="utf-8") as file:
                old_profiles = json.load(file)
            if isinstance(old_profiles, dict):
                profiles = old_profiles
        except (json.JSONDecodeError, OSError):
            pass

    if os.path.exists("counsel_history.json"):
        try:
            with open("counsel_history.json", "r", encoding="utf-8") as file:
                old_histories = json.load(file)
            if isinstance(old_histories, dict):
                histories = old_histories
            elif isinstance(old_histories, list):
                histories = {"legacy": {"name": "", "history": old_histories}}
        except (json.JSONDecodeError, OSError):
            pass

    with connect_db() as db:
        for student_id, profile in profiles.items():
            if not isinstance(profile, dict):
                continue
            name = str(profile.get("name", "")).strip()
            if not name:
                continue
            db.execute(
                """
                INSERT INTO profiles
                (student_id, name, major, strength, activities, concern, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(student_id) DO UPDATE SET
                    name=excluded.name,
                    major=excluded.major,
                    strength=excluded.strength,
                    activities=excluded.activities,
                    concern=excluded.concern,
                    updated_at=excluded.updated_at
                """,
                (
                    str(student_id),
                    name,
                    str(profile.get("major", "")),
                    str(profile.get("strength", "")),
                    str(profile.get("activities", "")),
                    str(profile.get("concern", "")),
                    datetime.now().isoformat(timespec="seconds"),
                ),
            )

        for student_id, record in histories.items():
            if student_id == "legacy" or not isinstance(record, dict):
                continue
            history = record.get("history", [])
            if not isinstance(history, list):
                continue
            existing = db.execute(
                "SELECT COUNT(*) FROM messages WHERE student_id = ?", (str(student_id),)
            ).fetchone()[0]
            if existing:
                continue
            for item in history:
                if not isinstance(item, dict):
                    continue
                time = str(item.get("time", datetime.now().isoformat(timespec="seconds")))
                question = str(item.get("question", "")).strip()
                answer = str(item.get("answer", "")).strip()
                if question:
                    db.execute(
                        "INSERT INTO messages(student_id, role, content, created_at) VALUES (?, 'user', ?, ?)",
                        (str(student_id), question, time),
                    )
                if answer:
                    db.execute(
                        "INSERT INTO messages(student_id, role, content, created_at) VALUES (?, 'assistant', ?, ?)",
                        (str(student_id), answer, time),
                    )


def get_profile(student_id):
    with connect_db() as db:
        row = db.execute(
            "SELECT student_id, name, major, strength, activities, concern FROM profiles WHERE student_id = ?",
            (student_id,),
        ).fetchone()
    if not row:
        return {
            "student_id": student_id,
            "name": "",
            "major": "",
            "strength": "",
            "activities": "",
            "concern": "",
        }
    return dict(zip(("student_id", "name", "major", "strength", "activities", "concern"), row))


def save_profile(profile):
    with connect_db() as db:
        db.execute(
            """
            INSERT INTO profiles
            (student_id, name, major, strength, activities, concern, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(student_id) DO UPDATE SET
                name=excluded.name,
                major=excluded.major,
                strength=excluded.strength,
                activities=excluded.activities,
                concern=excluded.concern,
                updated_at=excluded.updated_at
            """,
            (
                profile["student_id"],
                profile["name"],
                profile["major"],
                profile["strength"],
                profile["activities"],
                profile["concern"],
                datetime.now().isoformat(timespec="seconds"),
            ),
        )


def get_messages(student_id, limit=30):
    with connect_db() as db:
        rows = db.execute(
            """
            SELECT role, content FROM messages
            WHERE student_id = ?
            ORDER BY id DESC LIMIT ?
            """,
            (student_id, limit),
        ).fetchall()
    return [{"role": role, "content": content} for role, content in reversed(rows)]


def save_message(student_id, role, content):
    with connect_db() as db:
        db.execute(
            "INSERT INTO messages(student_id, role, content, created_at) VALUES (?, ?, ?, ?)",
            (student_id, role, content, datetime.now().isoformat(timespec="seconds")),
        )


def system_prompt(profile, name, student_id):
    return (
        "당신은 진로·학업·학생부를 상담하는 따뜻하고 전문적인 한국 학생 상담교사입니다. "
        f"상담 대상은 {name} 학생(학번 {student_id})입니다.\n"
        "학생의 상황을 짧게 공감하고, 구체적이며 실행 가능한 답변을 자연스러운 한국어 존댓말로 제공합니다. "
        "확인되지 않은 사실을 추측하지 않고, 필요하면 한두 가지 추가 정보를 질문합니다. "
        "가능하면 결론 → 이유 → 바로 할 행동 순서로 정리합니다. "
        "강조가 도움이 될 때만 소량의 굵은 글씨나 번호를 사용하고 과도한 글머리 기호를 피합니다.\n"
        f"학생 프로필: {json.dumps(profile, ensure_ascii=False)}"
    )


def stream_openrouter(api_key, model, messages):
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "X-Title": "Student Counseling Chatbot",
        "HTTP-Referer": get_secret("OPENROUTER_SITE_URL", "http://localhost:8501"),
    }
    payload = {
        "model": model,
        "messages": messages,
        "stream": True,
        "temperature": 0.6,
        "top_p": 0.9,
    }

    response = requests.post(
        OPENROUTER_URL,
        headers=headers,
        json=payload,
        stream=True,
        timeout=(10, 180),
    )
    if not response.ok:
        raise RuntimeError(
            f"OpenRouter 오류 ({response.status_code}): {response.text[:800]}"
        )

    for line in response.iter_lines(decode_unicode=True):
        if not line:
            continue
        if line.startswith("data:"):
            line = line[5:].strip()
        if line == "[DONE]":
            break
        try:
            chunk = json.loads(line)
        except json.JSONDecodeError:
            continue
        choices = chunk.get("choices", [])
        if not choices:
            continue
        delta = choices[0].get("delta", {})
        content = delta.get("content")
        if content:
            yield content


st.set_page_config(
    page_title="학생 상담 챗봇",
    page_icon="🎓",
    layout="wide",
)

themes = {
    "핑크": ("#ec4899", "#db2777", "#fb7185", "#c026d3"),
    "블루": ("#2563eb", "#1d4ed8", "#38bdf8", "#6366f1"),
    "그린": ("#10b981", "#059669", "#34d399", "#0891b2"),
    "퍼플": ("#8b5cf6", "#7c3aed", "#c084fc", "#ec4899"),
    "선셋": ("#f97316", "#ea580c", "#facc15", "#f43f5e"),
    "레인보우": ("#06b6d4", "#7c3aed", "#22d3ee", "#f472b6"),
}

if "dark" not in st.session_state:
    st.session_state.dark = False
if "theme" not in st.session_state:
    st.session_state.theme = "블루"

theme = st.sidebar.selectbox("테마", list(themes), index=list(themes).index(st.session_state.theme))
dark = st.sidebar.toggle("다크 모드", value=st.session_state.dark)
st.session_state.theme = theme
st.session_state.dark = dark
primary, primary_dark, brand_a, brand_b = themes[theme]

dark_css = """
.stApp { background: #111521 !important; color: #edf1fa !important; }
[data-testid="stSidebar"] { background: #1b2030 !important; }
[data-testid="stSidebar"] * { color: #edf1fa !important; }
[data-testid="stChatMessage"] { background: #242a3a !important; }
[data-testid="stChatInput"] textarea { background: #242a3a !important; color: #edf1fa !important; }
.profile-card { background: #1b2030 !important; border-color: #30384a !important; }
""" if dark else ""

st.markdown(
    f"""
    <style>
    :root {{
        --primary: {primary};
        --primary-dark: {primary_dark};
    }}
    .stApp {{
        background: linear-gradient(135deg, #f7faff 0%, #fff 60%, {brand_a}18 100%);
    }}
    [data-testid="stSidebar"] {{
        background: rgba(255,255,255,.92);
        border-right: 1px solid #e8edf5;
    }}
    [data-testid="stSidebar"] [data-testid="stMarkdownContainer"] h2 {{
        color: {primary-dark};
    }}
    .profile-card {{
        border: 1px solid #e6ebf4;
        background: rgba(255,255,255,.88);
        border-radius: 16px;
        padding: 16px;
        margin-bottom: 14px;
        box-shadow: 0 10px 30px rgba(43,58,102,.06);
    }}
    .brand {{
        display: inline-grid;
        place-items: center;
        width: 44px;
        height: 44px;
        margin-right: 10px;
        border-radius: 13px;
        color: white;
        font-weight: 800;
        background: linear-gradient(135deg, {brand_a}, {brand_b});
    }}
    [data-testid="stChatMessage"][data-testid*="user"] {{
        background: transparent;
    }}
    .stButton > button {{
        border-radius: 10px;
        border: 1px solid {primary}33;
        color: {primary-dark};
        background: {primary}12;
        font-weight: 700;
    }}
    .stButton > button:hover {{
        border-color: {primary};
        color: white;
        background: {primary};
    }}
    {dark_css}
    </style>
    """,
    unsafe_allow_html=True,
)

init_db()
migrate_legacy_data()

with st.sidebar:
    st.markdown("## 🎓 학생 상담")
    student_id = st.text_input("학번", key="student_id_input", placeholder="예: 20101")
    student_name = st.text_input("이름", key="student_name_input")

    if student_id and student_name:
        loaded = get_profile(student_id)
        if "loaded_student" not in st.session_state or st.session_state.loaded_student != student_id:
            st.session_state.loaded_student = student_id
            st.session_state.profile_name = loaded["name"] or student_name
            st.session_state.profile_major = loaded["major"]
            st.session_state.profile_strength = loaded["strength"]
            st.session_state.profile_activities = loaded["activities"]
            st.session_state.profile_concern = loaded["concern"]
            st.session_state.history_loaded_for = None

        st.markdown('<div class="profile-card">', unsafe_allow_html=True)
        major = st.text_input("희망 학과", key="profile_major")
        strength = st.text_input("강점 과목", key="profile_strength")
        activities = st.text_area("세특 / 동아리 키워드", key="profile_activities", height=90)
        concern = st.text_area("현재 고민", key="profile_concern", height=90)
        st.markdown("</div>", unsafe_allow_html=True)

        if st.button("프로필 저장", use_container_width=True):
            save_profile(
                {
                    "student_id": student_id,
                    "name": student_name,
                    "major": major,
                    "strength": strength,
                    "activities": activities,
                    "concern": concern,
                }
            )
            st.success("프로필을 저장했습니다.")
    else:
        major = strength = activities = concern = ""

    if st.button("이전 상담 불러오기", use_container_width=True):
        st.session_state.history_loaded_for = student_id
        st.rerun()

    st.markdown("---")
    api_key = get_secret("OPENROUTER_API_KEY")
    model = get_secret("OPENROUTER_MODEL", DEFAULT_MODEL)
    if not api_key:
        st.warning("OPENROUTER_API_KEY가 필요합니다.")


col_title, col_download = st.columns([5, 1])
with col_title:
    st.markdown("### <span class='brand'>S</span> 학생 상담 챗봇", unsafe_allow_html=True)
    st.caption("진로 · 학업 · 학생부 상담")

if student_id and student_name:
    if st.session_state.get("history_loaded_for") != student_id:
        st.session_state.history_loaded_for = student_id

    if "display_history" not in st.session_state:
        st.session_state.display_history = {}
    if student_id not in st.session_state.display_history:
        st.session_state.display_history[student_id] = get_messages(student_id)

    history = st.session_state.display_history[student_id]

    with col_download:
        text = "\n\n".join(
            f"{'학생' if item['role'] == 'user' else '챗봇'}: {item['content']}"
            for item in history
        )
        st.download_button(
            "기록 다운로드",
            data=text,
            file_name=f"{student_id}_{student_name}_counsel_history.txt",
            mime="text/plain",
            use_container_width=True,
        )

    for item in history:
        with st.chat_message(item["role"]):
            st.markdown(item["content"])

    quick_prompts = [
        "내 세특에 넣을 구체적인 추천 활동과 문장을 제안해줘.",
        "희망 학과와 활동을 바탕으로 면접 질문을 만들어줘.",
        "관심 분야와 고민에 맞는 독서 추천과 읽는 이유를 알려줘.",
        "현실적인 진로 계획과 우선순위를 세워줘.",
        "내 강점 과목과 성적에 맞는 이번 주 공부 계획표를 만들어줘.",
        "동아리와 세특 키워드로 이어갈 심화 탐구 주제를 추천해줘.",
        "생기부에서 보완하면 좋은 활동을 구체적으로 알려줘.",
        "희망 학과 합격에 필요한 역량과 지금 할 준비를 알려줘.",
        "시험과 진로 고민 때문에 스트레스가 많아. 현실적인 방법을 알려줘.",
    ]

    quick_columns = st.columns(3)
    for index, prompt in enumerate(quick_prompts):
        if quick_columns[index % 3].button(prompt, key=f"quick_{index}", use_container_width=True):
            st.session_state.pending_prompt = prompt
            st.rerun()

    prompt = st.chat_input("궁금한 내용을 편하게 입력하세요")
    if "pending_prompt" in st.session_state:
        prompt = st.session_state.pop("pending_prompt")

    if prompt:
        profile = get_profile(student_id)
        history = st.session_state.display_history[student_id]
        history.append({"role": "user", "content": prompt})
        st.session_state.display_history[student_id] = history
        save_message(student_id, "user", prompt)

        with st.chat_message("user"):
            st.markdown(prompt)

        api_messages = [
            {"role": "system", "content": system_prompt(profile, student_name, student_id)}
        ]
        api_messages.extend(
            {"role": item["role"], "content": item["content"]}
            for item in history[-20:]
        )

        with st.chat_message("assistant"):
            answer = st.write_stream(
                stream_openrouter(api_key, model, api_messages)
            )

        if answer:
            history.append({"role": "assistant", "content": answer})
            st.session_state.display_history[student_id] = history
            save_message(student_id, "assistant", answer)
else:
    st.info("왼쪽에서 학번과 이름을 입력하고 이전 상담을 불러오거나 새 상담을 시작하세요.")
