import json
import os
import sqlite3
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
                ON CONFLICT(student_id) DO NOTHING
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

if "theme_select" not in st.session_state:
    st.session_state.theme_select = st.session_state.get("theme", "블루")
if "dark_toggle" not in st.session_state:
    st.session_state.dark_toggle = st.session_state.get("dark", False)

theme = st.session_state.theme_select
dark = st.session_state.dark_toggle
primary, primary_dark, brand_a, brand_b = themes[theme]

dark_css = """
.stApp, [data-testid="stHeader"] { background: #101526 !important; color: #edf1fa !important; }
[data-testid="stWidgetLabel"], [data-testid="stWidgetLabel"] p,
[data-testid="stCheckbox"] label, [data-testid="stCheckbox"] p { color: #e2e8f0 !important; }
[data-testid="stAlertContentInfo"], [data-testid="stAlertContentInfo"] p { color: #b9ddff !important; }
.stButton > button, [data-testid="stDownloadButton"] button { background: #253349 !important; color: #d5e7ff !important; border-color: #4d6a91 !important; }
.stButton > button:hover, [data-testid="stDownloadButton"] button:hover { background: #315887 !important; color: #fff !important; }
[data-testid="stChatMessage"] { background: #253349 !important; border-radius: 12px; }
[data-testid="stChatMessage"] p, [data-testid="stChatMessage"] li { color: #edf1fa !important; }
.st-key-profile_card, .st-key-chat_card { background: #1b2439 !important; border-color: #34405a !important; }
.st-key-conversation { background: #151e31 !important; border-color: #34405a !important; }
.welcome-title, .chat-title, .profile-title { color: #f4f6ff !important; }
.chat-kicker, .welcome-kicker { color: #9ac7ff !important; }
.welcome-copy, .welcome-tip, .chat-subtitle, .profile-subtitle { color: #becbe0 !important; }
.welcome-pill { color: #dce7ff !important; background: #293c58 !important; border-color: #405675 !important; }
.welcome-symbol { background: #304a72 !important; color: #dce8ff !important; }
""" if dark else ""

st.markdown(
    f"""
    <style>
    :root {{
        --primary: {primary};
        --primary-dark: {primary_dark};
    }}
    .stApp {{
        background:
            radial-gradient(circle at 7% 10%, {brand_a}24 0, transparent 28%),
            radial-gradient(circle at 95% 85%, {brand_b}19 0, transparent 32%),
            linear-gradient(135deg, #f7f9ff 0%, #fdfcff 52%, #f2f8ff 100%);
    }}
    [data-testid="stMainBlockContainer"] {{
        max-width: 2000px;
        width: 100%;
        padding: 5rem 2rem 2.5rem;
    }}
    @media (max-width: 700px) {{
        [data-testid="stMainBlockContainer"] {{ padding: 4.5rem 1rem 2rem; }}
    }}
    [data-testid="stHorizontalBlock"] {{
        align-items: stretch;
    }}
    .st-key-profile_card, .st-key-chat_card {{
        border: 1px solid rgba(210, 219, 237, .85);
        background: rgba(255, 255, 255, .96);
        border-radius: 22px;
        padding: 1.35rem;
        box-shadow: 0 16px 48px rgba(49, 70, 118, .09);
    }}
    .st-key-profile_card {{ border-top: 4px solid {brand_a}; }}
    .st-key-chat_card {{ border-top: 4px solid {primary}; }}
    .st-key-conversation {{
        background: linear-gradient(155deg, #f6f9ff 0%, #fbf9ff 100%);
        border: 1px solid #e8edfa;
        border-radius: 18px;
        padding: 1rem;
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
    .profile-title, .chat-title {{
        color: #202a43;
        font-size: 1.4rem;
        font-weight: 800;
        letter-spacing: -.04em;
        line-height: 1.25;
    }}
    .profile-subtitle, .chat-subtitle {{
        margin-top: .35rem;
        color: #75829a;
        font-size: .84rem;
        line-height: 1.45;
    }}
    .chat-kicker {{
        color: {primary};
        font-size: .69rem;
        font-weight: 800;
        letter-spacing: .12em;
        margin-bottom: .3rem;
    }}
    .welcome {{ text-align: center; padding: 1.4rem .8rem 1rem; }}
    .welcome-symbol {{
        display: grid;
        place-items: center;
        width: 66px;
        height: 66px;
        margin: 0 auto 1rem;
        border-radius: 22px;
        background: linear-gradient(145deg, {brand_a}45, {brand_b}36);
        color: {primary_dark};
        font-size: 2rem;
        box-shadow: 0 10px 24px {primary}18;
    }}
    .welcome-kicker {{ color: {primary}; font-size: .7rem; font-weight: 800; letter-spacing: .09em; }}
    .welcome-title {{ color: #25314c; font-size: 1.35rem; font-weight: 800; letter-spacing: -.04em; margin: .4rem 0; }}
    .welcome-copy {{ color: #6e7b92; font-size: .9rem; line-height: 1.6; }}
    .welcome-pills {{ display: flex; flex-wrap: wrap; justify-content: center; gap: .45rem; margin: 1rem 0; }}
    .welcome-pill {{ border: 1px solid #e3eafb; background: #fff; color: #5d7199; border-radius: 999px; padding: .35rem .75rem; font-size: .75rem; font-weight: 650; }}
    .welcome-tip {{ color: #72819c; font-size: .8rem; line-height: 1.5; }}
    [data-testid="stChatInput"] {{
        border: 0;
    }}
    [data-testid="stChatInput"] textarea {{
        border-radius: 14px;
        font-size: 16px;
    }}
    [data-testid="stChatMessage"] {{
        border-radius: 16px;
        padding: 14px 16px;
        background: #fff;
        box-shadow: 0 4px 16px rgba(53, 74, 115, .05);
    }}
    [data-testid="stChatMessage"]:has([aria-label="Chat message from user"]) {{
        background: {primary}12;
    }}
    [data-testid="stChatMessage"] p, [data-testid="stChatMessage"] li {{
        font-size: 16px;
        line-height: 1.7;
    }}
    div[data-testid="column"] {{
        min-width: 0;
    }}
    .theme-label {{
        color: #738097;
        font-size: 12px;
        margin-bottom: 4px;
    }}
    .stButton > button {{
        border-radius: 12px;
        border: 1px solid {primary}2e;
        color: {primary_dark};
        background: {primary}0c;
        font-weight: 650;
    }}
    .stButton > button:hover {{
        border-color: {primary};
        color: white;
        background: {primary};
    }}
    @media (max-width: 700px) {{
        .st-key-quick_choices [data-testid="stHorizontalBlock"] {{ flex-wrap: nowrap; gap: .4rem; }}
        .st-key-quick_choices [data-testid="stColumn"] {{ width: auto !important; flex: 1 1 0 !important; min-width: 0 !important; }}
        .st-key-quick_choices button {{ font-size: .75rem; padding: .4rem .15rem; }}
    }}
    {dark_css}
    </style>
    """,
    unsafe_allow_html=True,
)

init_db()
migrate_legacy_data()

def render_welcome(ready):
    tip = (
        "아래에서 주제를 고르거나 궁금한 점을 직접 적어 주세요."
        if ready else "프로필에 학번과 이름을 입력하면 상담을 시작할 수 있어요."
    )
    st.markdown(
        f"""
        <div class="welcome">
            <div class="welcome-symbol">✦</div>
            <div class="welcome-kicker">나를 위한 상담 공간</div>
            <div class="welcome-title">오늘은 어떤 이야기를 나눠볼까요?</div>
            <div class="welcome-copy">작은 고민부터 차근차근, 함께 생각해 봐요.</div>
            <div class="welcome-pills">
                <span class="welcome-pill">진로 탐색</span>
                <span class="welcome-pill">학습 계획</span>
                <span class="welcome-pill">학교생활</span>
            </div>
            <div class="welcome-tip">{tip}</div>
        </div>
        """,
        unsafe_allow_html=True,
    )


left, right = st.columns([1, 2.8], gap="medium")

with left, st.container(border=True, key="profile_card"):
    st.markdown(
        "<div class='profile-title'><span class='brand'>S</span> 학생 프로필</div>"
        "<div class='profile-subtitle'>나를 조금 더 알려주면, 맞춤 상담에 도움이 돼요.</div>",
        unsafe_allow_html=True,
    )

    student_id = st.text_input("학번", key="student_id_input", placeholder="예: 20101").strip()
    if student_id:
        loaded = get_profile(student_id)
        if st.session_state.get("loaded_student") != student_id:
            st.session_state.loaded_student = student_id
            st.session_state.profile_name = loaded["name"]
            st.session_state.profile_major = loaded["major"]
            st.session_state.profile_strength = loaded["strength"]
            st.session_state.profile_activities = loaded["activities"]
            st.session_state.profile_concern = loaded["concern"]

    student_name = st.text_input(
        "이름", key="profile_name", placeholder="이름을 입력하세요", disabled=not student_id
    ).strip()

    if student_id:
        major = st.text_input("희망 학과", key="profile_major")
        strength = st.text_input("강점 과목", key="profile_strength")
        activities = st.text_area("세특 / 동아리 키워드", key="profile_activities", height=85)
        concern = st.text_area("현재 고민", key="profile_concern", height=85)

        col_save, col_load = st.columns(2)
        with col_save:
            if st.button("프로필 저장", use_container_width=True):
                if not student_name:
                    st.warning("이름을 먼저 입력해 주세요.")
                else:
                    save_profile({
                        "student_id": student_id,
                        "name": student_name,
                        "major": major,
                        "strength": strength,
                        "activities": activities,
                        "concern": concern,
                    })
                    st.success("프로필을 저장했습니다.")
        with col_load:
            if st.button("이전 상담 불러오기", use_container_width=True):
                if "display_history" not in st.session_state:
                    st.session_state.display_history = {}
                st.session_state.display_history[student_id] = get_messages(student_id)
                st.rerun()
    else:
        major = strength = activities = concern = ""
        st.caption("학번을 입력하면 프로필을 작성할 수 있습니다.")

api_key = get_secret("OPENROUTER_API_KEY")
model = get_secret("OPENROUTER_MODEL", DEFAULT_MODEL)

with right, st.container(border=True, key="chat_card"):
    head_left, head_theme, head_dark, head_download = st.columns([4, 2, 1.2, 1.3])
    with head_left:
        st.markdown(
            "<div class='chat-kicker'>YOUR COUNSELING SPACE</div>"
            "<div class='chat-title'>학생 상담 챗봇</div>"
            "<div class='chat-subtitle'>진로 · 학업 · 학교생활, 편하게 이야기해요</div>",
            unsafe_allow_html=True,
        )
    with head_theme:
        st.selectbox("테마", list(themes), key="theme_select", label_visibility="collapsed")
    with head_dark:
        st.toggle("다크", key="dark_toggle")

    if student_id and student_name:
        if "display_history" not in st.session_state:
            st.session_state.display_history = {}
        if student_id not in st.session_state.display_history:
            st.session_state.display_history[student_id] = get_messages(student_id)
        history = st.session_state.display_history[student_id]

        with head_download:
            text = "\n\n".join(
                f"{'학생' if item['role'] == 'user' else '챗봇'}: {item['content']}"
                for item in history
            )
            st.download_button(
                "기록 저장",
                data=text,
                file_name=f"{student_id}_{student_name}_history.txt",
                mime="text/plain",
                use_container_width=True,
            )

        conversation = st.container(height=420, border=False, key="conversation")
        with conversation:
            if not history:
                render_welcome(ready=True)
            for item in history:
                with st.chat_message(item["role"], avatar="👩‍🎓" if item["role"] == "user" else "🤖"):
                    st.markdown(item["content"])

        st.caption("빠른 상담 주제를 선택하거나 아래에 직접 질문해 보세요.")
        quick_prompts = [
            "세특 추천",
            "면접 질문",
            "독서 추천",
            "진로 설계",
            "학습 계획",
            "탐구 주제",
            "생기부 점검",
            "합격 전략",
            "마음 돌보기",
        ]
        prompt_details = {
            "세특 추천": "내 세특에 넣을 구체적인 추천 활동과 문장을 제안해줘.",
            "면접 질문": "희망 학과와 활동을 바탕으로 면접 질문을 만들어줘.",
            "독서 추천": "관심 분야와 고민에 맞는 독서 추천과 읽는 이유를 알려줘.",
            "진로 설계": "현실적인 진로 계획과 우선순위를 세워줘.",
            "학습 계획": "내 강점 과목과 성적에 맞는 이번 주 공부 계획표를 만들어줘.",
            "탐구 주제": "동아리와 세특 키워드로 이어갈 심화 탐구 주제를 추천해줘.",
            "생기부 점검": "생기부에서 보완하면 좋은 활동을 구체적으로 알려줘.",
            "합격 전략": "희망 학과 합격에 필요한 역량과 지금 할 준비를 알려줘.",
            "마음 돌보기": "시험과 진로 고민 때문에 스트레스가 많아. 현실적인 방법을 알려줘.",
        }

        with st.container(key="quick_choices"):
            quick_columns = st.columns(3)
            for index, label in enumerate(quick_prompts):
                if quick_columns[index % 3].button(label, key=f"quick_{index}", use_container_width=True):
                    st.session_state.pending_prompt = prompt_details[label]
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

            with conversation, st.chat_message("user", avatar="👩‍🎓"):
                st.markdown(prompt)

            api_messages = [
                {"role": "system", "content": system_prompt(profile, student_name, student_id)}
            ]
            api_messages.extend(
                {"role": item["role"], "content": item["content"]}
                for item in history[-20:]
            )

            if not api_key:
                answer = "OPENROUTER_API_KEY가 설정되지 않았습니다."
                with conversation, st.chat_message("assistant", avatar="🤖"):
                    st.markdown(answer)
            else:
                try:
                    with conversation, st.chat_message("assistant", avatar="🤖"):
                        answer = st.write_stream(
                            stream_openrouter(api_key, model, api_messages)
                        )
                except Exception as error:
                    with conversation, st.chat_message("assistant", avatar="🤖"):
                        st.markdown(f"답변 생성 중 오류가 발생했습니다: {error}")
                    answer = f"답변 생성 중 오류가 발생했습니다: {error}"

            if answer:
                history.append({"role": "assistant", "content": answer})
                st.session_state.display_history[student_id] = history
                save_message(student_id, "assistant", answer)
    else:
        with st.container(height=420, border=False, key="conversation"):
            render_welcome(ready=False)
        st.chat_input("학번과 이름을 입력한 뒤 메시지를 보내세요", disabled=True)
