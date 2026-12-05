"""대시보드 계정 관리 (노트북에서만 실행, Supabase Auth 관리자 API).

    python -m dashboard.users list                       # 계정 목록 (이메일, 역할)
    python -m dashboard.users add <이메일> [--admin]      # 계정 만들기 (비밀번호는 화면에 안 보이게 입력)
    python -m dashboard.users role <이메일> admin|viewer  # 역할 바꾸기 (다음 로그인부터 적용)
    python -m dashboard.users remove <이메일>             # 계정 지우기

- .env의 SUPABASE_URL, SUPABASE_SERVICE_KEY(secret 키)를 쓴다. 이 키는 노트북에만 둔다.
- 역할은 app_metadata.role에 넣는다. app_metadata는 secret 키로만 바뀌므로 사용자가 스스로 관리자가 될 수 없다.
- 이메일 외 개인정보(이름·전화)는 받지 않는다.
"""
from __future__ import annotations

import argparse
import getpass
import json
import os
import sys
import urllib.parse

from common.config import load_env_file
from dashboard.app.auth import _urllib_request

ROLES = ("admin", "viewer")
MIN_PASSWORD = 8


class Admin:
    def __init__(self, url: str, key: str, request=None):
        self.base, self.key = url.rstrip("/"), key
        self.request = request or _urllib_request

    def _call(self, method: str, path: str, body: dict | None = None):
        h = {"apikey": self.key, "Content-Type": "application/json"}
        if self.key.startswith("eyJ"):            # 예전 service_role 키(JWT)
            h["Authorization"] = f"Bearer {self.key}"
        status, data = self.request(method, f"{self.base}/auth/v1/admin{path}", h,
                                    json.dumps(body).encode() if body is not None else None)
        if status >= 300:
            try:
                msg = json.loads(data).get("msg") or json.loads(data).get("message") or data[:200]
            except ValueError:
                msg = data[:200]
            raise SystemExit(f"Supabase 오류 {status}: {msg}")
        return json.loads(data) if data else {}

    def users(self) -> list[dict]:
        out, page = [], 1
        while True:
            got = self._call("GET", f"/users?page={page}&per_page=200").get("users", [])
            out += got
            if len(got) < 200:
                return out
            page += 1

    def find(self, email: str) -> dict:
        email = email.strip().lower()
        for u in self.users():
            if (u.get("email") or "").lower() == email:
                return u
        raise SystemExit(f"계정이 없습니다: {email}")

    def add(self, email: str, password: str, role: str) -> dict:
        return self._call("POST", "/users", {"email": email.strip().lower(), "password": password,
                                             "email_confirm": True, "app_metadata": {"role": role}})

    def set_role(self, email: str, role: str) -> dict:
        u = self.find(email)
        return self._call("PUT", f"/users/{urllib.parse.quote(u['id'])}", {"app_metadata": {"role": role}})

    def remove(self, email: str) -> None:
        u = self.find(email)
        self._call("DELETE", f"/users/{urllib.parse.quote(u['id'])}")


def role_of(u: dict) -> str:
    return "admin" if (u.get("app_metadata") or {}).get("role") == "admin" else "viewer"


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="대시보드 계정 관리 (Supabase Auth)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list")
    a = sub.add_parser("add")
    a.add_argument("email")
    a.add_argument("--admin", action="store_true")
    r = sub.add_parser("role")
    r.add_argument("email")
    r.add_argument("role", choices=ROLES)
    d = sub.add_parser("remove")
    d.add_argument("email")
    args = ap.parse_args(argv)

    load_env_file()
    url, key = os.environ.get("SUPABASE_URL", ""), os.environ.get("SUPABASE_SERVICE_KEY", "")
    if not (url and key):
        raise SystemExit(".env에 SUPABASE_URL, SUPABASE_SERVICE_KEY가 필요합니다")
    adm = Admin(url, key)

    if args.cmd == "list":
        for u in sorted(adm.users(), key=lambda u: (role_of(u) != "admin", u.get("email") or "")):
            print(f"{role_of(u):6}  {u.get('email')}  (마지막 로그인 {str(u.get('last_sign_in_at') or '-')[:16]})")
    elif args.cmd == "add":
        pw = getpass.getpass("비밀번호 (8자 이상, 화면에 안 보임): ")
        if len(pw) < MIN_PASSWORD:
            raise SystemExit(f"비밀번호는 {MIN_PASSWORD}자 이상")
        if pw != getpass.getpass("한 번 더: "):
            raise SystemExit("비밀번호가 서로 다릅니다")
        adm.add(args.email, pw, "admin" if args.admin else "viewer")
        print(f"만들었습니다: {args.email} ({'admin' if args.admin else 'viewer'})")
    elif args.cmd == "role":
        adm.set_role(args.email, args.role)
        print(f"{args.email} → {args.role} (다음 로그인부터 적용. 이미 로그인한 화면은 로그아웃 후 다시)")
    elif args.cmd == "remove":
        if input(f"{args.email} 계정을 지울까요? (y/N) ").strip().lower() == "y":
            adm.remove(args.email)
            print("지웠습니다")


if __name__ == "__main__":
    sys.exit(main())
