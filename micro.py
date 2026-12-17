from __future__ import annotations

import ctypes
import json
import os
import sys
import time
from pathlib import Path

APP_NAME = "Agent Next Micro"
VERSION = "1.0"
PREFIX = "dpapi:"

DEFAULT_CONFIG = {
    "base_url": "https://api.deepseek.com",
    "api_key": "",
    "model": "deepseek-chat",
    "reasoning_effort": "off",
    "send_thinking_off": False,
    "max_tokens": 4096,
    "temperature": 0.7,
    "timeout": 120,
    "system_prompt": "",
    "language": "zh",
}

DEFAULT_SESSION = {
    "title": "",
    "prompt": "",
    "messages": [],
}

MENU = """\
============================================================
  1  发送消息            2  新对话
  3  继续对话            4  查看最近对话
  5  设置                6  提示词
  7  导出                  8  重新生成
  0  退出
============================================================"""


def app_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def data_dir() -> Path:
    return app_dir() / "data"


def now() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


class _Blob(ctypes.Structure):
    _fields_ = [("cbData", ctypes.c_uint32), ("pbData", ctypes.c_void_p)]


def _blob(payload: bytes):
    buffer = ctypes.create_string_buffer(payload, len(payload))
    return _Blob(len(payload), ctypes.cast(buffer, ctypes.c_void_p)), buffer


def protect(text: str) -> str:
    value = str(text or "")
    if not value or value.startswith(PREFIX) or sys.platform != "win32":
        return value
    try:
        source, _buf = _blob(value.encode("utf-8"))
        target = _Blob()
        ok = ctypes.windll.crypt32.CryptProtectData(
            ctypes.byref(source), None, None, None, None, 1, ctypes.byref(target)
        )
        if not ok:
            return value
        try:
            data = ctypes.string_at(target.pbData, target.cbData)
        finally:
            ctypes.windll.kernel32.LocalFree(ctypes.c_void_p(target.pbData))
        import base64

        return PREFIX + base64.b64encode(data).decode("ascii")
    except Exception:
        return value


def unprotect(text: str) -> str:
    value = str(text or "")
    if not value.startswith(PREFIX):
        return value
    if sys.platform != "win32":
        return ""
    try:
        import base64

        data = base64.b64decode(value[len(PREFIX):])
        source, _buf = _blob(data)
        target = _Blob()
        ok = ctypes.windll.crypt32.CryptUnprotectData(
            ctypes.byref(source), None, None, None, None, 1, ctypes.byref(target)
        )
        if not ok:
            return ""
        try:
            raw = ctypes.string_at(target.pbData, target.cbData)
        finally:
            ctypes.windll.kernel32.LocalFree(ctypes.c_void_p(target.pbData))
        return raw.decode("utf-8", "replace")
    except Exception:
        return ""


def read_json(path: Path, default: dict) -> dict:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default
    if not isinstance(value, dict):
        return default
    merged = dict(default)
    merged.update(value)
    return merged


def write_json(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp")
    temp.write_text(json.dumps(value, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    os.replace(str(temp), str(path))


def mask(secret: str) -> str:
    if len(secret) <= 8:
        return "*" * len(secret)
    return secret[:3] + "*" * (len(secret) - 6) + secret[-3:]


class Store:
    def __init__(self, base: Path | None = None):
        self.base = Path(base) if base is not None else data_dir()
        self.sessions = self.base / "sessions"
        self.sessions.mkdir(parents=True, exist_ok=True)
        self.config_path = self.base / "config.json"
        config = read_json(self.config_path, DEFAULT_CONFIG)
        config["api_key"] = unprotect(str(config.get("api_key") or ""))
        self.config = config
        self.session_path = self.base / "current.txt"

    def save_config(self) -> None:
        stored = dict(self.config)
        stored["api_key"] = protect(str(stored.get("api_key") or ""))
        write_json(self.config_path, stored)

    def session_file(self, session_id: str) -> Path:
        return self.sessions / (session_id + ".json")

    def list_sessions(self) -> list:
        items = []
        for path in sorted(self.sessions.glob("*.json"), reverse=True):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            items.append((path.stem, data))
        return items

    def load_current(self) -> tuple:
        session_id = ""
        try:
            session_id = self.session_path.read_text(encoding="utf-8").strip()
        except OSError:
            pass
        path = self.session_file(session_id) if session_id else None
        if path is not None and path.exists():
            return session_id, read_json(path, DEFAULT_SESSION)
        return self.new_session()

    def new_session(self) -> tuple:
        session_id = time.strftime("%Y%m%d-%H%M%S") + "-" + str(int(time.time() * 1000) % 1000)
        session = dict(DEFAULT_SESSION)
        session["messages"] = []
        session["title"] = "新对话"
        session["created_at"] = now()
        self.save_session(session_id, session)
        return session_id, session

    def save_session(self, session_id: str, session: dict) -> None:
        session["updated_at"] = now()
        write_json(self.session_file(session_id), session)
        try:
            self.session_path.write_text(session_id, encoding="utf-8")
        except OSError:
            pass


class KeyReader:
    def read(self, prompt: str = "") -> str:
        if prompt:
            sys.stdout.write(prompt)
            sys.stdout.flush()
        try:
            return input().strip()
        except EOFError:
            return "0"
        except KeyboardInterrupt:
            return "0"


def build_api_messages(session: dict, config: dict) -> list:
    prompt = str(session.get("prompt") or config.get("system_prompt") or "").strip()
    messages = []
    if prompt:
        messages.append({"role": "system", "content": prompt})
    for item in session.get("messages", []):
        role = item.get("role")
        if role not in ("user", "assistant"):
            continue
        if item.get("error") and not item.get("content"):
            continue
        content = str(item.get("content") or "")
        if role == "assistant" and not content:
            continue
        messages.append({"role": role, "content": content})
    return messages


def extra_fields(config: dict) -> dict:
    effort = str(config.get("reasoning_effort") or "off").lower()
    extra = {}
    if effort in ("low", "medium", "high", "max"):
        extra["reasoning_effort"] = effort
    elif config.get("send_thinking_off"):
        extra["enable_thinking"] = False
    return extra


def make_client(config: dict):
    from openai import OpenAI

    return OpenAI(
        api_key=str(config.get("api_key") or ""),
        base_url=str(config.get("base_url") or ""),
        timeout=float(config.get("timeout") or 120),
    )


def stream_reply(client, config: dict, messages: list, on_content=None, on_reasoning=None) -> tuple:
    effort = str(config.get("reasoning_effort") or "off").lower()
    allow_reasoning = effort in ("low", "medium", "high", "max")
    extra = extra_fields(config)

    def request(extra_body: dict):
        kwargs = {
            "model": str(config.get("model") or "deepseek-chat"),
            "messages": messages,
            "stream": True,
            "max_tokens": int(config.get("max_tokens") or 4096),
            "temperature": float(config.get("temperature") or 0.7),
        }
        if extra_body:
            kwargs["extra_body"] = extra_body
        return client.chat.completions.create(**kwargs)

    try:
        stream = request(extra)
    except Exception as exc:
        status = getattr(exc, "status_code", None)
        if extra and status in (400, 404, 422):
            stream = request({})
        else:
            raise

    content_parts = []
    reasoning_parts = []
    started_reason = False
    started_content = False
    for chunk in stream:
        choices = getattr(chunk, "choices", None) or []
        if not choices:
            continue
        delta = choices[0].delta
        reasoning = getattr(delta, "reasoning_content", None)
        if reasoning is None:
            extra_data = getattr(delta, "model_extra", None) or {}
            reasoning = extra_data.get("reasoning_content")
        if reasoning:
            if allow_reasoning:
                if not started_reason:
                    if started_content:
                        sys.stdout.write("\n")
                    sys.stdout.write("[思考]\n")
                    started_reason = True
                reasoning_parts.append(reasoning)
                sys.stdout.write(reasoning)
                sys.stdout.flush()
                if on_reasoning is not None:
                    on_reasoning(reasoning)
        text = getattr(delta, "content", None) or ""
        if text:
            if not started_content:
                if started_reason or reasoning_parts:
                    sys.stdout.write("\n\n")
                started_content = True
            content_parts.append(text)
            sys.stdout.write(text)
            sys.stdout.flush()
            if on_content is not None:
                on_content(text)
    sys.stdout.write("\n")
    return "".join(content_parts), "".join(reasoning_parts) if allow_reasoning else ""


def active_prompt(session: dict, config: dict) -> str:
    return str(session.get("prompt") or config.get("system_prompt") or "")


def trim_history(session: dict, keep_last: int = 40) -> None:
    messages = session.get("messages", [])
    if len(messages) <= keep_last:
        return
    cut = len(messages) - keep_last
    while cut < len(messages) and messages[cut].get("role") != "user":
        cut += 1
    if cut < len(messages):
        del messages[:cut]


def show_chat(session: dict, config: dict) -> None:
    print("")
    print("模型：%s" % config.get("model", ""))
    print("接口：%s" % config.get("base_url", ""))
    prompt = active_prompt(session, config)
    print("提示词：%s" % ("已设置（%d 字）" % len(prompt) if prompt else "未设置"))
    messages = session.get("messages", [])
    if not messages:
        print("（暂无消息，按 1 发送第一条）")
        return
    start = max(0, len(messages) - 6)
    if start:
        print("……前 %d 条已省略" % start)
    for item in messages[start:]:
        who = "你" if item.get("role") == "user" else "AI"
        print("\n[%s] %s" % (who, item.get("content", "")))
        error = item.get("error")
        if error:
            print("[错误] %s" % error)


def ask_text(prompt: str, default: str = "") -> str:
    hint = "（当前：%s）" % default if default else ""
    try:
        value = input("%s%s> " % (prompt, hint))
    except EOFError:
        return default
    value = value.strip()
    if not value:
        return default
    return value


def setup_wizard(store: Store) -> None:
    config = store.config
    print("\n首次使用，请填写接口信息。直接回车保留默认值。")
    config["base_url"] = ask_text("接口地址", config.get("base_url", ""))
    key = ask_text("API Key", mask(config.get("api_key", "")) if config.get("api_key") else "")
    if key and key != mask(config.get("api_key", "")):
        config["api_key"] = key
    config["model"] = ask_text("模型", config.get("model", ""))
    store.save_config()
    print("设置已保存。")


def run_setup(store: Store) -> None:
    config = store.config
    print("\n--- 设置 ---")
    config["base_url"] = ask_text("接口地址", config.get("base_url", ""))
    key = ask_text("API Key", mask(config.get("api_key", "")) if config.get("api_key") else "")
    if key and key != mask(config.get("api_key", "")):
        config["api_key"] = key
    config["model"] = ask_text("模型", config.get("model", ""))
    config["reasoning_effort"] = ask_text("思考强度 off/low/medium/high/max", config.get("reasoning_effort", "off"))
    try:
        config["max_tokens"] = int(ask_text("单次回复上限 tokens", str(config.get("max_tokens", 4096))) or 4096)
    except ValueError:
        print("tokens 必须是整数，保留原值。")
    try:
        config["temperature"] = float(ask_text("温度", str(config.get("temperature", 0.7))) or 0.7)
    except ValueError:
        print("温度必须是数字，保留原值。")
    store.save_config()
    print("设置已保存。")


def run_prompt(store: Store, session: dict) -> None:
    print("\n--- 提示词 ---")
    current = active_prompt(session, store.config)
    print("当前生效：%s" % (current or "（空）"))
    value = ask_text("输入新的对话提示词（留空不改，输入 - 清除）", "")
    if value == "-":
        session["prompt"] = ""
        store.save_session(store.session_id, session)
        print("对话提示词已清除。")
    elif value:
        session["prompt"] = value
        store.save_session(store.session_id, session)
        print("对话提示词已保存。")


def send_message(store: Store, session: dict, text: str, regenerate: bool = False) -> None:
    config = store.config
    if not config.get("api_key"):
        print("还没有 API Key，按 5 打开设置。")
        return
    messages = session.setdefault("messages", [])
    if regenerate:
        if not messages or messages[-1].get("role") != "assistant":
            print("最后一条不是 AI 回复，无法重新生成。")
            return
        messages.pop()
    else:
        messages.append({"role": "user", "content": text})
        trim_history(session)
    api_messages = build_api_messages(session, config)
    print("")
    try:
        client = make_client(config)
        content, reasoning = stream_reply(client, config, api_messages)
    except KeyboardInterrupt:
        print("\n已停止。")
        return
    except Exception as exc:
        status = getattr(exc, "status_code", None)
        message = str(exc)
        print("\n请求失败%s：%s" % ("（HTTP %s）" % status if status else "", message))
        if not regenerate:
            messages.append({"role": "assistant", "content": "", "error": message})
        store.save_session(store.session_id, session)
        return
    messages.append(
        {
            "role": "assistant",
            "content": content,
            "reasoning": reasoning,
            "created_at": now(),
        }
    )
    if session.get("title") in ("", "新对话") and len(messages) >= 1:
        first = next((m.get("content", "") for m in messages if m.get("role") == "user"), "")
        session["title"] = (first[:24] + "…") if len(first) > 24 else first or "新对话"
    store.save_session(store.session_id, session)


def export_session(store: Store, session: dict) -> None:
    target = store.base / ("export-" + time.strftime("%Y%m%d-%H%M%S") + ".json")
    payload = {
        "format": "Agent Next High Compatibility",
        "version": 1,
        "title": session.get("title") or "对话",
        "api": store.config.get("model", ""),
        "prompt": session.get("prompt") or store.config.get("system_prompt") or "",
        "exported_at": now(),
        "messages": [
            {
                "role": m.get("role"),
                "content": m.get("content", ""),
                "reasoning": m.get("reasoning", ""),
                "attachments": [],
            }
            for m in session.get("messages", [])
            if not (m.get("error") and not m.get("content"))
        ],
    }
    target.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("已导出：%s" % target)


def list_and_pick(store: Store, current_id: str) -> tuple:
    items = store.list_sessions()
    if not items:
        print("还没有对话。")
        return current_id, None
    print("\n--- 最近对话 ---")
    for index, (session_id, data) in enumerate(items[:15], 1):
        title = data.get("title") or "未命名"
        mark = "*" if session_id == current_id else " "
        print("%s %2d. %s  [%s, %d 条]" % (mark, index, title, session_id[:8], len(data.get("messages", []))))
    raw = ask_text("输入编号切换（回车返回）", "")
    if not raw:
        return current_id, None
    try:
        index = int(raw) - 1
        session_id, data = items[index]
    except (ValueError, IndexError):
        print("没有这个编号。")
        return current_id, None
    return session_id, data


def main() -> int:
    if sys.platform == "win32":
        try:
            ctypes.windll.kernel32.SetConsoleTitleW(APP_NAME)
        except Exception:
            pass
    try:
        sys.stdout.reconfigure(errors="replace")
    except Exception:
        pass
    store = Store()
    if not store.config.get("api_key"):
        setup_wizard(store)
    session_id, session = store.load_current()
    store.session_id = session_id
    print("\n%s %s" % (APP_NAME, VERSION))
    print("模型：%s  |  接口：%s" % (store.config.get("model", ""), store.config.get("base_url", "")))
    print("输入 1 发送消息，0 退出。")
    show_chat(session, store.config)

    while True:
        print("")
        print(MENU)
        key = KeyReader().read("请选择> ")
        if key == "0":
            print("再见。")
            return 0
        if key == "1":
            text = ask_text("你（输入空行返回菜单）", "")
            if text:
                send_message(store, session, text)
        elif key == "2":
            session_id, session = store.new_session()
            store.session_id = session_id
            print("已新建对话。")
            show_chat(session, store.config)
        elif key == "3":
            session_id, session = store.load_current()
            store.session_id = session_id
            print("已载入最近的对话。")
            show_chat(session, store.config)
        elif key == "4":
            new_id, data = list_and_pick(store, session_id)
            if data is not None:
                session_id, session = new_id, data
                store.session_id = session_id
                store.session_path.write_text(session_id, encoding="utf-8")
                print("已切换对话。")
                show_chat(session, store.config)
        elif key == "5":
            run_setup(store)
        elif key == "6":
            run_prompt(store, session)
        elif key == "7":
            export_session(store, session)
        elif key == "8":
            send_message(store, session, "", regenerate=True)
        else:
            print("无效选项。")


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        print("\n已退出。")
        raise SystemExit(0)
