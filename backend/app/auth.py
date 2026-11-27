"""轻量三端鉴权：标准库 PBKDF2 密码哈希 + HMAC-SHA256 Bearer Token。"""
import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from typing import Callable

from fastapi import Depends, Header, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from .database import get_db
from .models import FamilyAuthorization, Patient, UserAccount

TOKEN_TTL_SECONDS = 7 * 24 * 3600
_PBKDF2_ITERATIONS = 120_000


def _auth_secret() -> bytes:
    return os.getenv("YXH_AUTH_SECRET", "yxh-local-dev-secret-2026").encode("utf-8")


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, _PBKDF2_ITERATIONS)
    return f"pbkdf2_sha256${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    try:
        scheme, salt_hex, digest_hex = stored_hash.split("$", 2)
        if scheme != "pbkdf2_sha256":
            return False
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(digest_hex)
    except ValueError:
        return False
    actual = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, _PBKDF2_ITERATIONS)
    return hmac.compare_digest(actual, expected)


def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64url_decode(text: str) -> bytes:
    padding = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + padding)


def create_access_token(user: UserAccount) -> str:
    payload = {
        "uid": user.id,
        "role": user.role,
        "exp": int(time.time()) + TOKEN_TTL_SECONDS,
    }
    encoded = _b64url_encode(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    sig = _b64url_encode(hmac.new(_auth_secret(), encoded.encode("ascii"), hashlib.sha256).digest())
    return f"{encoded}.{sig}"


def decode_access_token(token: str) -> dict:
    try:
        encoded, sig = token.split(".", 1)
    except ValueError as exc:
        raise HTTPException(401, "登录凭证格式无效，请重新登录") from exc
    expected_sig = _b64url_encode(hmac.new(_auth_secret(), encoded.encode("ascii"), hashlib.sha256).digest())
    if not hmac.compare_digest(sig, expected_sig):
        raise HTTPException(401, "登录凭证校验失败，请重新登录")
    try:
        payload = json.loads(_b64url_decode(encoded).decode("utf-8"))
    except Exception as exc:
        raise HTTPException(401, "登录凭证解析失败，请重新登录") from exc
    if not isinstance(payload, dict) or int(payload.get("exp", 0)) < int(time.time()):
        raise HTTPException(401, "登录已过期，请重新登录")
    return payload


def get_current_user(
    authorization: str | None = Header(default=None),
    db: Session = Depends(get_db),
) -> UserAccount:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(401, "请先登录后再访问")
    token = authorization.split(" ", 1)[1].strip()
    payload = decode_access_token(token)
    user = db.get(UserAccount, int(payload.get("uid", 0)))
    if user is None:
        raise HTTPException(401, "当前账号不存在，请重新登录")
    return user


def require_roles(*roles: str) -> Callable:
    def _checker(user: UserAccount = Depends(get_current_user)) -> UserAccount:
        if user.role not in roles:
            raise HTTPException(403, "当前角色无权执行此操作")
        return user

    return _checker


def accessible_patients(db: Session, user: UserAccount) -> list[Patient]:
    if user.role == "nurse":
        return list(db.scalars(select(Patient).order_by(Patient.id)).all())
    if user.role == "patient":
        if user.patient_id is None:
            return []
        patient = db.get(Patient, user.patient_id)
        return [patient] if patient is not None else []
    if user.role == "family":
        patient_ids = list(
            db.scalars(
                select(FamilyAuthorization.patient_id).where(
                    FamilyAuthorization.grantee_id == user.id,
                    FamilyAuthorization.revoked_at.is_(None),
                    FamilyAuthorization.status.in_(["active", "demo_only"]),
                )
            ).all()
        )
        if not patient_ids:
            return []
        return list(db.scalars(select(Patient).where(Patient.id.in_(patient_ids)).order_by(Patient.id)).all())
    return []


def ensure_patient_access(db: Session, user: UserAccount, patient_id: int, *, allow_family: bool = True) -> Patient:
    patient = db.get(Patient, patient_id)
    if patient is None:
        raise HTTPException(404, "未找到患者")
    if user.role == "nurse":
        return patient
    if user.role == "patient":
        if user.patient_id != patient.id:
            raise HTTPException(403, "仅可访问本人健康档案")
        return patient
    if user.role == "family":
        if not allow_family:
            raise HTTPException(403, "子女端仅支持查看，无权修改该档案")
        auth = db.scalar(
            select(FamilyAuthorization.id).where(
                FamilyAuthorization.grantee_id == user.id,
                FamilyAuthorization.patient_id == patient.id,
                FamilyAuthorization.revoked_at.is_(None),
                FamilyAuthorization.status.in_(["active", "demo_only"]),
            )
        )
        if auth is None:
            raise HTTPException(403, "尚未获得该患者档案的查看授权")
        return patient
    raise HTTPException(403, "无权访问该患者档案")
