from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from typing import Dict, Any, Optional
import hashlib
import hmac
import re
import secrets
import time
from datetime import datetime
from pymongo import ReturnDocument
from app.security.firebase_auth import get_current_user, require_verified_user
from app.schemas.requests import UserProfileUpdate
from app.schemas.responses import UserResponse
from app.database.mongo import get_database

router = APIRouter(prefix="/auth", tags=["Authentication"])

ROLE_ALIASES = {
    "citizen": "Customer",
    "customer": "Customer",
    "employee": "Employee",
    "officer": "Employee",
    "admin": "Administrator",
    "administrator": "Administrator",
    "technician": "Technician",
    "electric": "Technician",
}

DEFAULT_PERSONA_IDS = {
    "Customer": "CUST0001",
    "Employee": "EMP0001",
    "Administrator": "ADM0001",
    "Technician": "TECH0001",
}

class RoleLoginRequest(BaseModel):
    role: str = "Customer"
    username: Optional[str] = ""
    password: Optional[str] = ""

class CitizenRegisterRequest(BaseModel):
    name: str
    email: str
    password: str
    city: Optional[str] = "Vizag"

def _hash_password(password: str, salt: Optional[str] = None) -> str:
    salt_hex = salt or secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt_hex.encode("utf-8"), 100_000)
    return f"{salt_hex}${dk.hex()}"

def _verify_password(password: str, stored_hash: str) -> bool:
    if "$" not in stored_hash:
        return False
    salt_hex, _ = stored_hash.split("$", 1)
    return hmac.compare_digest(_hash_password(password, salt_hex), stored_hash)

@router.post("/login")
async def role_login(payload: RoleLoginRequest):
    """Role-aware portal login supporting both credential sign-in and 1-click demo personas."""
    db = get_database()
    canonical_role = ROLE_ALIASES.get(payload.role.strip().lower(), payload.role.strip())
    if canonical_role not in DEFAULT_PERSONA_IDS:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Unsupported role: {payload.role}")

    ident = (payload.username or "").strip()
    if not ident:
        persona_id = DEFAULT_PERSONA_IDS[canonical_role]
        user_doc = db.users.find_one({"user_id": persona_id})
    else:
        safe_pattern = f"^{re.escape(ident)}$"
        user_doc = db.users.find_one({
            "role": canonical_role,
            "$or": [
                {"user_id": {"$regex": safe_pattern, "$options": "i"}},
                {"email": {"$regex": safe_pattern, "$options": "i"}},
                {"name": {"$regex": safe_pattern, "$options": "i"}},
            ]
        })

    if not user_doc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=f"No {canonical_role} account found for '{ident}'.")
    if user_doc.get("is_active") is False:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="This account has been deactivated.")

    stored_hash = user_doc.get("password_hash")
    if stored_hash and not _verify_password(payload.password or "", stored_hash):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid password for this account.")

    clean_user = {k: v for k, v in user_doc.items() if k not in ("_id", "password_hash")}
    db.audit_logs.insert_one({
        "audit_id": f"AUD_LGN_{int(time.time() * 1000)}",
        "user_id": clean_user["user_id"],
        "role": clean_user["role"],
        "action": "PORTAL_LOGIN",
        "timestamp": datetime.now().isoformat(),
        "resource": f"users/{clean_user['user_id']}",
        "details": f"Signed in as {clean_user['role']} via login dialog",
        "status": "SUCCESS"
    })
    return {"success": True, "user": clean_user}

@router.post("/register", status_code=status.HTTP_201_CREATED)
async def register_citizen(payload: CitizenRegisterRequest):
    """Creates a new Citizen (Customer) account in MongoDB and signs them in."""
    db = get_database()
    email = payload.email.strip().lower()
    if not email or not payload.name.strip():
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Full name and email/username are required.")
    if len(payload.password) < 4:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Password must be at least 4 characters.")

    if db.users.find_one({"email": {"$regex": f"^{re.escape(email)}$", "$options": "i"}}):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="An account with this email/username already exists.")

    counter_doc = db.counters.find_one_and_update(
        {"_id": "customer_id"},
        {"$inc": {"seq": 1}},
        upsert=True,
        return_document=ReturnDocument.AFTER
    )
    seq_num = counter_doc.get("seq", 101)
    user_id = f"CUST{seq_num:04d}"

    new_user = {
        "user_id": user_id,
        "firebase_uid": None,
        "name": payload.name.strip(),
        "email": email,
        "role": "Customer",
        "city": (payload.city or "Vizag").strip() or "Vizag",
        "department": "Customer",
        "password_hash": _hash_password(payload.password),
        "preferred_language": "English",
        "notifications": {"sms": False, "email": True, "whatsapp": False},
        "email_verified": True,
        "is_active": True,
        "status": "Active",
        "created_at": datetime.now().isoformat()
    }
    db.users.insert_one(dict(new_user))
    db.audit_logs.insert_one({
        "audit_id": f"AUD_REG_{int(time.time() * 1000)}",
        "user_id": user_id,
        "role": "Customer",
        "action": "CITIZEN_REGISTER",
        "timestamp": datetime.now().isoformat(),
        "resource": f"users/{user_id}",
        "details": f"Registered new citizen account ({email})",
        "status": "SUCCESS"
    })
    clean_user = {k: v for k, v in new_user.items() if k != "password_hash"}
    return {"success": True, "user": clean_user}

@router.get("/me", response_model=UserResponse)
async def get_me(current_user: Dict[str, Any] = Depends(get_current_user)):
    """
    Returns the currently authenticated user with their verified role from MongoDB.
    """
    return UserResponse(
        user_id=current_user["user_id"],
        firebase_uid=current_user["firebase_uid"],
        name=current_user["name"],
        email=current_user["email"],
        role=current_user["role"],
        city=current_user.get("city", "Vizag"),
        department=current_user.get("department", "Citizen"),
        phone=current_user.get("phone"),
        dob=current_user.get("dob"),
        photo_url=current_user.get("photo_url"),
        gender=current_user.get("gender"),
        address=current_user.get("address"),
        meter_number=current_user.get("meter_number"),
        emergency_contact=current_user.get("emergency_contact"),
        preferred_language=current_user.get("preferred_language", "English"),
        notifications=current_user.get("notifications"),
        email_verified=current_user.get("email_verified", True),
        is_active=current_user.get("is_active", True),
        status=current_user.get("status", "Active"),
        created_at=current_user.get("created_at")
    )

@router.put("/profile")
async def update_profile(payload: UserProfileUpdate, current_user: Dict[str, Any] = Depends(get_current_user)):
    """
    Updates the authenticated user's profile details and persists directly to MongoDB Atlas.
    """
    db = get_database()
    user_id = current_user["user_id"]
    update_data = {k: v for k, v in payload.dict().items() if v is not None}
    # Security guard: never allow client-side role or identity tampering
    update_data.pop("role", None)
    update_data.pop("user_id", None)
    update_data.pop("firebase_uid", None)
    update_data.pop("is_active", None)
    update_data.pop("status", None)

    
    if update_data:
        db.users.update_one({"user_id": user_id}, {"$set": update_data})
        
        # Write to audit_logs
        db.audit_logs.insert_one({
            "audit_id": f"AUD_PRF_{int(time.time() * 1000)}",
            "user_id": user_id,
            "role": current_user["role"],
            "action": "PROFILE_UPDATE",
            "timestamp": datetime.now().isoformat(),
            "resource": f"users/{user_id}",
            "details": f"Updated profile fields: {list(update_data.keys())}",
            "status": "SUCCESS"
        })

    updated = db.users.find_one({"user_id": user_id}) or current_user
    if "_id" in updated:
        del updated["_id"]
    return {"success": True, "user": updated, "message": "Profile updated successfully in MongoDB Atlas"}

