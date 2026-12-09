from fastapi import APIRouter, Depends, HTTPException, Query, status
from typing import Dict, Any, List, Optional
from datetime import datetime
import math
from app.security.firebase_auth import get_current_user, require_verified_user, require_role
from app.security.rbac import UserRole, RBACManager
from app.schemas.requests import ServiceRequestCreate, TechnicianDispatchUpdate, ServiceRequestUpdate
from app.schemas.responses import ServiceRequestResponse
from app.database.mongo import get_database

router = APIRouter(prefix="/requests", tags=["Service Requests"])

def _haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """Computes great-circle distance in kilometers between two GPS coordinates."""
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return round(2 * r * math.atan2(math.sqrt(a), math.sqrt(1 - a)), 2)

@router.get("", response_model=Dict[str, Any])
async def list_service_requests(
    customer_id: Optional[str] = Query(None),
    utility: Optional[str] = Query(None),
    status_filter: Optional[str] = Query(None, alias="status"),
    priority: Optional[str] = Query(None),
    q: Optional[str] = Query(None),
    limit: int = Query(25, ge=1, le=100),
    offset: int = Query(0, ge=0),
    current_user: Dict[str, Any] = Depends(get_current_user)
):
    db = get_database()
    query: Dict[str, Any] = {}

    # RBAC: Customers can only query their own records
    if current_user["role"] == UserRole.CUSTOMER.value:
        query["customer_id"] = current_user["user_id"]
    elif customer_id:
        query["customer_id"] = customer_id

    if utility:
        query["utility"] = utility
    if status_filter:
        query["status"] = status_filter
    if priority:
        query["priority"] = priority
    if q:
        query["$or"] = [
            {"request_id": {"$regex": q, "$options": "i"}},
            {"description": {"$regex": q, "$options": "i"}},
            {"service_location": {"$regex": q, "$options": "i"}}
        ]

    total = db.service_requests.count_documents(query)
    records = list(db.service_requests.find(query).sort("created_at", -1).skip(offset).limit(limit))

    for r in records:
        if "_id" in r:
            del r["_id"]
        if not r.get("department"):
            r["department"] = f"{r.get('utility', 'General')} Department"

    total_pages = (total + limit - 1) // limit if limit > 0 else 1
    return {
        "total": total,
        "total_pages": total_pages,
        "limit": limit,
        "offset": offset,
        "records": records,
        "requests": records
    }

@router.get("/{request_id}", response_model=Dict[str, Any])
async def get_service_request(request_id: str, current_user: Dict[str, Any] = Depends(get_current_user)):
    db = get_database()
    req = db.service_requests.find_one({"request_id": request_id.upper()})
    if not req:
        raise HTTPException(status_code=404, detail=f"Service request '{request_id}' not found.")

    # RBAC Ownership check
    RBACManager.validate_customer_ownership(
        caller_id=current_user["user_id"],
        caller_role=current_user["role"],
        target_customer_id=req.get("customer_id", "")
    )

    if "_id" in req:
        del req["_id"]

    # Linked complaints
    linked_complaints = list(db.complaints.find({"request_id": req.get("request_id")}))
    for c in linked_complaints:
        if "_id" in c:
            del c["_id"]

    req["linked_complaints"] = linked_complaints
    return req

@router.post("", response_model=Dict[str, Any], status_code=status.HTTP_201_CREATED)
async def create_service_request(payload: ServiceRequestCreate, current_user: Dict[str, Any] = Depends(get_current_user)):
    db = get_database()

    # RBAC check: Customers cannot create tickets on behalf of other customers
    if current_user["role"] == UserRole.CUSTOMER.value or not payload.customer_id:
        payload.customer_id = current_user["user_id"]

    # Atomic sequence generation from counters collection with fallback
    seq_doc = db.counters.find_one_and_update(
        {"_id": "service_request_id"},
        {"$inc": {"seq": 1}},
        upsert=True,
        return_document=True
    )
    next_num = seq_doc.get("seq", 501)
    latest = db.service_requests.find_one(sort=[("request_id", -1)])
    if latest and latest.get("request_id"):
        try:
            num = int(str(latest["request_id"]).replace("SR", ""))
            if num >= next_num:
                next_num = num + 1
                db.counters.update_one({"_id": "service_request_id"}, {"$set": {"seq": next_num}})
        except Exception:
            pass

    request_id = f"SR{str(next_num).zfill(6)}"
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    department = getattr(payload, "department", None) or f"{payload.utility} Department"

    doc = {
        "request_id": request_id,
        "customer_id": payload.customer_id,
        "utility": payload.utility,
        "department": department,
        "request_type": payload.request_type,
        "status": "Submitted",
        "priority": payload.priority,
        "created_at": now,
        "updated_at": now,
        "service_location": payload.service_location,
        "latitude": payload.latitude or 17.4482,
        "longitude": payload.longitude or 78.3845,
        "description": payload.description,
        "assigned_staff_id": "EMP0001",
        "technician_name": "Rajesh Kumar (Lead Technician)",
        "technician_phone": "+91 98480 22319",
        "technician_status": "En Route",
        "technician_location": "Tech Zone Feeder Hub (En Route)",
        "technician_lat": (payload.latitude + 0.012) if payload.latitude else 17.4602,
        "technician_lng": (payload.longitude + 0.008) if payload.longitude else 78.3925,
        "technician_eta_mins": 14,
        "technician_distance_km": 1.8,
        "gps_updated_at": now
    }

    db.service_requests.insert_one(doc)

    # Log audit
    db.audit_logs.insert_one({
        "audit_id": f"AUD_{int(datetime.now().timestamp() * 1000)}",
        "user_id": current_user["user_id"],
        "role": current_user["role"],
        "action": "CREATE_SERVICE_REQUEST",
        "timestamp": now,
        "resource": request_id,
        "details": f"Created {payload.utility} request at {payload.service_location or 'N/A'}",
        "status": "SUCCESS"
    })

    return {
        "success": True,
        "request_id": request_id,
        "message": f"Service request '{request_id}' created successfully."
    }

@router.get("/{request_id}/tracking", response_model=Dict[str, Any])
async def get_service_request_tracking(request_id: str, current_user: Dict[str, Any] = Depends(get_current_user)):
    """
    Returns real-time GPS telemetry for the assigned field technician and customer destination.
    """
    db = get_database()
    req = db.service_requests.find_one({"request_id": request_id.upper()})
    if not req:
        raise HTTPException(status_code=404, detail=f"Service request '{request_id}' not found.")

    # RBAC Ownership check
    RBACManager.validate_customer_ownership(
        caller_id=current_user["user_id"],
        caller_role=current_user["role"],
        target_customer_id=req.get("customer_id", "")
    )

    cust_lat = req.get("latitude") or 17.4482
    cust_lng = req.get("longitude") or 78.3845
    tech_status = req.get("technician_status", "En Route")
    if tech_status in ["Arrived at Site", "Completed"] and req.get("technician_lat") is None:
        tech_lat = cust_lat
        tech_lng = cust_lng
    else:
        tech_lat = req.get("technician_lat") or (cust_lat + 0.012)
        tech_lng = req.get("technician_lng") or (cust_lng + 0.008)

    default_loc = (req.get("service_location") or "Customer Premises (On Site)") if tech_status in ["Arrived at Site", "Completed"] else "Regional Utility Depot / En Route"
    tech_location = req.get("technician_location") or default_loc
    eta_mins = 0 if tech_status in ["Arrived at Site", "Completed"] else req.get("technician_eta_mins", 14)
    dist_km = 0.0 if tech_status in ["Arrived at Site", "Completed"] else req.get("technician_distance_km", 1.8)
    is_arrived_or_done = tech_status in ["Arrived at Site", "Inspection Completed", "Completed"] or req.get("status") == "Completed"
    is_completed = tech_status == "Completed" or req.get("status") == "Completed"

    return {
        "request_id": req.get("request_id"),
        "customer_id": req.get("customer_id"),
        "utility": req.get("utility"),
        "status": req.get("status", "Submitted"),
        "service_location": req.get("service_location"),
        "customer_coordinates": {"lat": cust_lat, "lng": cust_lng},
        "technician": {
            "name": req.get("technician_name", "Rajesh Kumar (Senior Technician)"),
            "phone": req.get("technician_phone", "+91 98480 22319"),
            "vehicle": "AP 28 TE 4421 (Utility Van #3)",
            "status": tech_status,
            "location": tech_location,
            "coordinates": {"lat": tech_lat, "lng": tech_lng},
            "eta_mins": eta_mins,
            "distance_km": dist_km,
            "notes": req.get("technician_notes"),
            "last_ping": req.get("gps_updated_at") or req.get("updated_at") or datetime.now().strftime("%H:%M:%S")
        },
        "steps": [
            {"step": "Ticket Verified", "time": "Verified", "done": True},
            {"step": "Crew Dispatched", "time": "Dispatched", "done": True},
            {"step": "En Route", "time": "Arrived" if is_arrived_or_done else f"~{eta_mins} mins", "done": is_arrived_or_done, "active": not is_arrived_or_done},
            {"step": "Site Inspection", "time": "Completed" if is_completed else ("On Site Now" if tech_status == "Arrived at Site" else "Pending"), "done": is_completed, "active": tech_status == "Arrived at Site"}
        ]
    }

@router.patch("/{request_id}/dispatch", response_model=Dict[str, Any])
async def update_technician_dispatch(
    request_id: str,
    payload: TechnicianDispatchUpdate,
    current_user: Dict[str, Any] = Depends(require_role([UserRole.TECHNICIAN, UserRole.EMPLOYEE, UserRole.ADMINISTRATOR]))
):
    """
    Operations endpoint for field technicians and dispatch operators to update live GPS, location, ETA, and progress.
    """
    db = get_database()
    req = db.service_requests.find_one({"request_id": request_id.upper()})
    if not req:
        raise HTTPException(status_code=404, detail=f"Service request '{request_id}' not found.")

    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    update_fields: Dict[str, Any] = {"updated_at": now, "gps_updated_at": now}

    cust_lat = req.get("latitude") or 17.4482
    cust_lng = req.get("longitude") or 78.3845

    if payload.technician_name:
        update_fields["technician_name"] = payload.technician_name
    if payload.technician_phone:
        update_fields["technician_phone"] = payload.technician_phone
    if payload.technician_location is not None:
        update_fields["technician_location"] = payload.technician_location.strip()
    if payload.technician_lat is not None:
        update_fields["technician_lat"] = payload.technician_lat
    if payload.technician_lng is not None:
        update_fields["technician_lng"] = payload.technician_lng

    if payload.technician_lat is not None and payload.technician_lng is not None:
        computed_dist = _haversine_km(payload.technician_lat, payload.technician_lng, cust_lat, cust_lng)
        if payload.technician_distance_km is None:
            update_fields["technician_distance_km"] = computed_dist
        if payload.technician_eta_mins is None:
            update_fields["technician_eta_mins"] = 0 if computed_dist <= 0.1 else max(2, min(45, round(computed_dist / 0.35)))

    if payload.technician_status:
        update_fields["technician_status"] = payload.technician_status
        if payload.technician_status == "Arrived at Site":
            update_fields["technician_eta_mins"] = 0
            update_fields["technician_distance_km"] = 0.0
            update_fields["technician_lat"] = payload.technician_lat if payload.technician_lat is not None else cust_lat
            update_fields["technician_lng"] = payload.technician_lng if payload.technician_lng is not None else cust_lng
            if not payload.technician_location:
                update_fields["technician_location"] = req.get("service_location") or "Customer Premises (On Site)"
            update_fields["status"] = "In Progress"
        elif payload.technician_status == "Completed":
            update_fields["technician_eta_mins"] = 0
            update_fields["technician_distance_km"] = 0.0
            update_fields["status"] = "Completed"
        elif payload.technician_status == "En Route" and not payload.technician_location and not req.get("technician_location"):
            update_fields["technician_location"] = f"En Route toward {req.get('service_location') or 'Customer Premises'}"

    if payload.technician_eta_mins is not None:
        update_fields["technician_eta_mins"] = payload.technician_eta_mins
    if payload.technician_distance_km is not None:
        update_fields["technician_distance_km"] = payload.technician_distance_km
    if payload.status:
        update_fields["status"] = payload.status
    if payload.notes:
        update_fields["technician_notes"] = payload.notes

    db.service_requests.update_one({"request_id": request_id.upper()}, {"$set": update_fields})

    # Log audit
    db.audit_logs.insert_one({
        "audit_id": f"AUD_{int(datetime.now().timestamp() * 1000)}",
        "user_id": current_user["user_id"],
        "role": current_user["role"],
        "action": "UPDATE_TECHNICIAN_DISPATCH",
        "timestamp": now,
        "resource": request_id.upper(),
        "details": f"Updated dispatch status to {payload.technician_status or req.get('technician_status', 'En Route')} | Location: {update_fields.get('technician_location', req.get('technician_location', 'Updated GPS'))}",
        "status": "SUCCESS"
    })

    updated_req = db.service_requests.find_one({"request_id": request_id.upper()}, {"_id": 0})
    return {
        "success": True,
        "request_id": request_id.upper(),
        "message": "Technician GPS location and telemetry updated successfully.",
        "request": updated_req
    }

@router.patch("/{request_id}", response_model=Dict[str, Any])
@router.put("/{request_id}", response_model=Dict[str, Any])
async def update_service_request(
    request_id: str,
    payload: ServiceRequestUpdate,
    current_user: Dict[str, Any] = Depends(require_role([UserRole.TECHNICIAN, UserRole.EMPLOYEE, UserRole.ADMINISTRATOR]))
):
    """
    Operations endpoint for operations staff to Accept, Assign, and Update service requests.
    """
    db = get_database()
    req = db.service_requests.find_one({"request_id": request_id.upper()})
    if not req:
        raise HTTPException(status_code=404, detail=f"Service request '{request_id}' not found.")

    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    update_fields: Dict[str, Any] = {"updated_at": now}

    if payload.status:
        update_fields["status"] = payload.status
    if payload.priority:
        update_fields["priority"] = payload.priority
    if payload.technician_name:
        update_fields["technician_name"] = payload.technician_name
    if payload.technician_phone:
        update_fields["technician_phone"] = payload.technician_phone
    if payload.assigned_staff_id:
        update_fields["assigned_staff_id"] = payload.assigned_staff_id
    if payload.scheduled_window:
        update_fields["scheduled_window"] = payload.scheduled_window
    if payload.operational_notes:
        update_fields["operational_notes"] = payload.operational_notes
    if payload.service_location:
        update_fields["service_location"] = payload.service_location

    db.service_requests.update_one({"request_id": request_id.upper()}, {"$set": update_fields})

    # Log audit trail
    db.audit_logs.insert_one({
        "audit_id": f"AUD_{int(datetime.now().timestamp() * 1000)}",
        "user_id": current_user["user_id"],
        "role": current_user["role"],
        "action": "OPERATIONS_ACCEPT_REQUEST" if payload.status in ["Assigned", "In Progress"] else "OPERATIONS_UPDATE_REQUEST",
        "timestamp": now,
        "resource": request_id.upper(),
        "details": f"Status updated to '{payload.status or req.get('status')}', Assigned: '{payload.technician_name or req.get('technician_name', 'None')}'",
        "status": "SUCCESS"
    })

    updated_doc = db.service_requests.find_one({"request_id": request_id.upper()})
    if updated_doc and "_id" in updated_doc:
        del updated_doc["_id"]

    return {
        "success": True,
        "request_id": request_id.upper(),
        "message": f"Service request '{request_id}' updated successfully.",
        "request": updated_doc
    }
