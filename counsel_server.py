import json
import os
import re
import urllib.request
from datetime import datetime
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlparse

PORT = 8000
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
PROFILE_FILE = os.path.join(BASE_DIR, "student_profile.json")
HISTORY_FILE = os.path.join(BASE_DIR, "counsel_history.json")
HTML_FILE = os.path.join(BASE_DIR, "counsel_bot.html")
OLLAMA_URL = "http://localhost:11434/api/chat"
DEFAULT_PROFILE = {}
OLLAMA_TIMEOUT = 180


def read_json(path, default):
    if not os.path.exists(path):
        write_json(path, default)
    try:
        with open(path, "r", encoding="utf-8") as file:
            data = json.load(file)
        return data if isinstance(data, type(default)) else default
    except (json.JSONDecodeError, UnicodeDecodeError, OSError):
        write_json(path, default)
        return default


def write_json(path, data):
    with open(path, "w", encoding="utf-8") as file:
        json.dump(data, file, ensure_ascii=False, indent=2)


def read_profiles():
    data = read_json(PROFILE_FILE, {})
    return data if isinstance(data, dict) else {}


def read_histories():
    data = read_json(HISTORY_FILE, {})
    if isinstance(data, dict):
        return data
    if isinstance(data, list):
        return {"legacy": {"name": "", "history": data}}
    return {}


def get_query(path):
    return parse_qs(urlparse(path).query)


def clean_answer(answer):
    answer = re.sub(r"<think>.*?</think>", "", answer, flags=re.S | re.I).strip()
    answer = re.sub(r"(?m)^[#]+\s*", "", answer)
    answer = re.sub(r"\n{3,}", "\n\n", answer)
    return answer


class Handler(BaseHTTPRequestHandler):
    def send_json(self, status, data):
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def read_request_json(self):
        length = int(self.headers.get("Content-Length", 0))
        return json.loads(self.rfile.read(length).decode("utf-8")) if length else {}

    def do_GET(self):
        path = urlparse(self.path).path
        query = get_query(self.path)
        if path == "/":
            try:
                with open(HTML_FILE, "rb") as file:
                    body = file.read()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            except FileNotFoundError:
                self.send_json(404, {"error": "counsel_bot.html을 찾을 수 없습니다."})
        elif path == "/api/profile":
            student_id = query.get("student_id", [""])[0].strip()
            if not student_id:
                self.send_json(200, DEFAULT_PROFILE)
                return
            profile = read_profiles().get(student_id, {
                "student_id": student_id,
                "name": "",
            })
            self.send_json(200, profile)
        elif path == "/api/history":
            student_id = query.get("student_id", [""])[0].strip()
            record = read_histories().get(student_id if student_id else "legacy")
            if not isinstance(record, dict):
                record = {"name": "", "history": []}
            self.send_json(200, record.get("history", []))
        else:
            self.send_json(404, {"error": "요청한 경로를 찾을 수 없습니다."})

    def do_POST(self):
        path = urlparse(self.path).path
        if path == "/api/profile":
            try:
                profile = self.read_request_json()
                student_id = str(profile.get("student_id", "")).strip()
                name = str(profile.get("name", "")).strip()
                if not student_id or not name:
                    self.send_json(400, {"error": "학번과 이름은 필수입니다."})
                    return
                profiles = read_profiles()
                profiles[student_id] = profile
                write_json(PROFILE_FILE, profiles)
                self.send_json(200, {"ok": True})
            except (json.JSONDecodeError, UnicodeDecodeError):
                self.send_json(400, {"error": "올바른 JSON이 필요합니다."})
        elif path == "/api/counsel":
            try:
                data = self.read_request_json()
                question = data.get("question", "").strip()
                student_id = str(data.get("student_id", "")).strip()
                name = str(data.get("name", "")).strip()
                if not question:
                    self.send_json(400, {"error": "question이 필요합니다."})
                    return
                if not student_id or not name:
                    self.send_json(400, {"error": "학번과 이름을 먼저 입력해주세요."})
                    return

                profiles = read_profiles()
                profile = profiles.get(student_id, data)
                histories = read_histories()
                record = histories.get(student_id, {"name": name, "history": []})
                if not isinstance(record, dict):
                    record = {"name": name, "history": []}
                history = record.get("history", [])
                if not isinstance(history, list):
                    history = []
                messages = [
                    {
                        "role": "system",
                        "content": (
                            f"당신은 진로와 학업을 상담하는 한국어 상담 선생님입니다. "
                            f"상담 대상은 {name} 학생(학번 {student_id})입니다. "
                            "반말이나 과도한 수식어를 사용하지 말고, 자연스러운 존댓말로 답하세요. "
                            "학생의 상황을 먼저 짧게 공감한 뒤, 구체적인 조언과 실행 가능한 다음 행동을 제시하세요. "
                            "프로필에 없는 사실을 추측하지 말고, 답변은 간결하고 읽기 쉽게 정리하세요. "
                            "별표나 마크다운을 반드시 피할 필요는 없으며, 강조가 자연스러울 때만 소량 사용하세요. "
                            "다음은 학생 프로필입니다: "
                            + json.dumps(profile, ensure_ascii=False)
                        ),
                    }
                ]
                for item in history[-10:]:
                    if item.get("question"):
                        messages.append({"role": "user", "content": item["question"]})
                    if item.get("answer"):
                        messages.append({"role": "assistant", "content": item["answer"]})
                messages.append({"role": "user", "content": question})
                payload = {
                    "model": "qwen3.5:4b",
                    "messages": messages,
                    "stream": False,
                    "options": {
                        "temperature": 0.4,
                        "top_p": 0.9
                    },
                }

                request = urllib.request.Request(
                    OLLAMA_URL,
                    data=json.dumps(payload).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(request, timeout=OLLAMA_TIMEOUT) as response:
                    ollama = json.loads(response.read().decode("utf-8"))

                answer = clean_answer(ollama.get("message", {}).get("content", ""))
                histories = read_histories()
                record = histories.get(student_id, {"name": name, "history": []})
                history = record.get("history", []) if isinstance(record, dict) else []
                if not isinstance(history, list):
                    history = []
                history.append(
                    {
                        "time": datetime.now().isoformat(timespec="seconds"),
                        "question": question,
                        "answer": answer,
                    }
                )
                histories[student_id] = {"name": name, "history": history}
                write_json(HISTORY_FILE, histories)
                self.send_json(200, {"answer": answer})
            except urllib.error.URLError as error:
                self.send_json(502, {"error": f"Ollama 연결 실패: {error}"})
            except (json.JSONDecodeError, UnicodeDecodeError):
                self.send_json(400, {"error": "올바른 JSON이 필요합니다."})
            except Exception as error:
                self.send_json(500, {"error": str(error)})
        else:
            self.send_json(404, {"error": "요청한 경로를 찾을 수 없습니다."})

    def log_message(self, format, *args):
        print("%s - %s" % (self.address_string(), format % args))


if __name__ == "__main__":
    read_json(PROFILE_FILE, {})
    read_json(HISTORY_FILE, {})
    server = HTTPServer(("0.0.0.0", 8000), Handler)
    print(f"Counsel server running on http://localhost:8000")
    server.serve_forever()