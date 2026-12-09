import re
import time
import requests
from typing import Dict, Any, List, Optional
from datetime import datetime
from app.config import settings
from app.agents.tools import AgentTools
from app.database.mongo import get_database
from app.services.stats_service import StatsService

class AgentQueryRouter:
    # In-memory storage for multi-step conversational flows per user
    active_grievance_flows: Dict[str, Dict[str, Any]] = {}
    active_service_request_flows: Dict[str, Dict[str, Any]] = {}
    active_admin_ingest_flows: Dict[str, Dict[str, Any]] = {}
    @staticmethod
    def log_audit(user_id: str, role: str, action: str, resource: str, details: str = "", status: str = "SUCCESS"):
        try:
            db = get_database()
            audit_entry = {
                "audit_id": f"AUD_{int(time.time() * 1000)}",
                "user_id": user_id,
                "role": role,
                "action": action,
                "timestamp": datetime.now().isoformat(),
                "resource": resource,
                "details": details,
                "status": status
            }
            db.audit_logs.insert_one(audit_entry)
        except Exception as e:
            print(f"Audit log failed: {e}")

    @classmethod
    def handle_conversational_grievance(cls, query: str, lower: str, user_id: str, role: str, start_time: float) -> Optional[Dict[str, Any]]:
        db = get_database()
        
        # 1. Cancellation or Intent Switch check
        if any(k in lower for k in ["cancel", "abort", "exit", "stop", "restart", "nevermind"]):
            if user_id in cls.active_grievance_flows:
                del cls.active_grievance_flows[user_id]
            cls.log_audit(user_id, role, "CANCEL_GRIEVANCE_FLOW", "chatbot", "Cancelled flow", "CANCELLED")
            return {
                "reply": "❌ Grievance submission has been cancelled. How else can I assist you with your utility services?",
                "intent": "GRIEVANCE_CANCELLED",
                "citations": [],
                "cards": [],
                "action_buttons": [
                    {"text": "List All Complaints", "action": "SEND_MESSAGE", "target": "Please list all complaints"},
                    {"text": "View Complaints", "action": "NAVIGATE", "target": "complaints"}
                ],
                "confidence": 1.0,
                "latency_ms": int((time.time() - start_time) * 1000)
            }

        # If user entered an intent for a service request or tracking, abort grievance flow and allow top-level routing
        is_sr_intent = any(k in lower for k in [
            "new connection", "add a new connection", "add connection", "apply for a new connection",
            "apply for connection", "apply for service", "new service request", "name ownership transfer",
            "ownership transfer", "name transfer", "transfer ownership", "change name on connection",
            "temporary disconnection", "temporary disconnect", "disconnect temporarily", "pause connection",
            "load change", "tariff upgrade", "change load", "increase load", "meter inspection",
            "test meter", "meter testing"
        ])
        is_tracking_intent = any(k in lower for k in [
            "track my request", "track request", "my requests", "request status", "ticket status",
            "show all pending complaints", "list all complaints", "please list all complaints",
            "my complaints", "complaint status", "check complaint", "track complaint"
        ])
        if (is_sr_intent or is_tracking_intent) and user_id in cls.active_grievance_flows:
            del cls.active_grievance_flows[user_id]
            return None

        # Retrieve or initialize session
        flow = cls.active_grievance_flows.get(user_id)
        if not flow:
            flow = {"step": "COLLECT_UTILITY", "data": {}}
            cls.active_grievance_flows[user_id] = flow
            
            # Pre-extraction if user provided details upfront
            if any(k in lower for k in ["electricity", "power"]): flow["data"]["utility"] = "Electricity"
            elif any(k in lower for k in ["water", "sewage", "pressure"]): flow["data"]["utility"] = "Water"
            elif "gas" in lower: flow["data"]["utility"] = "Gas"
            elif any(k in lower for k in ["telecom", "broadband", "fiber"]): flow["data"]["utility"] = "Telecom"
            elif any(k in lower for k in ["waste", "sanitation", "garbage"]): flow["data"]["utility"] = "Solid Waste"

            if "billing" in lower or "bill" in lower: flow["data"]["category"] = "Billing Dispute"
            elif "outage" in lower or "blackout" in lower: flow["data"]["category"] = "Service Outage"
            elif "pressure" in lower: flow["data"]["category"] = "Low Pressure"
            elif "voltage" in lower or "fluctuation" in lower or "surge" in lower: flow["data"]["category"] = "Voltage Fluctuation"
            elif "meter" in lower: flow["data"]["category"] = "Meter Issue"

            ward_match = re.search(r'\b(ward\s*\d+)\b', lower)
            if ward_match: flow["data"]["service_location"] = ward_match.group(1).title()

            if "critical" in lower: flow["data"]["priority"] = "Critical"
            elif "high" in lower: flow["data"]["priority"] = "High"
            elif "low" in lower: flow["data"]["priority"] = "Low"
            elif "medium" in lower: flow["data"]["priority"] = "Medium"

            sr_match = re.search(r'\b(SR\d{5,6})\b', query, re.IGNORECASE)
            if sr_match: flow["data"]["request_id"] = sr_match.group(1).upper()
        else:
            # We are in an active step; record user input for current step
            current_step = flow.get("step")
            
            if current_step == "COLLECT_UTILITY":
                if any(k in lower for k in ["electricity", "power", "electric", "current", "grid"]): flow["data"]["utility"] = "Electricity"
                elif any(k in lower for k in ["water", "sewage", "pipeline", "drainage", "aqua"]): flow["data"]["utility"] = "Water"
                elif "gas" in lower: flow["data"]["utility"] = "Gas"
                elif any(k in lower for k in ["telecom", "broadband", "fiber", "internet", "phone"]): flow["data"]["utility"] = "Telecom"
                elif any(k in lower for k in ["waste", "sanitation", "garbage", "trash", "cleaning"]): flow["data"]["utility"] = "Solid Waste"
                else: flow["data"]["utility"] = "Electricity"

            elif current_step == "COLLECT_CATEGORY":
                if "billing" in lower: flow["data"]["category"] = "Billing Dispute"
                elif "outage" in lower: flow["data"]["category"] = "Service Outage"
                elif "pressure" in lower: flow["data"]["category"] = "Low Pressure"
                elif "voltage" in lower or "fluctuation" in lower: flow["data"]["category"] = "Voltage Fluctuation"
                elif "meter" in lower: flow["data"]["category"] = "Meter Issue"
                elif "disconnection" in lower: flow["data"]["category"] = "Frequent Disconnection"
                else: flow["data"]["category"] = query.title()

            elif current_step == "COLLECT_REQUEST_ID":
                if any(k in lower for k in ["none", "skip", "no", "n/a", "na"]):
                    flow["data"]["request_id"] = None
                else:
                    sr_match = re.search(r'\b(SR\d{5,6})\b', query, re.IGNORECASE)
                    flow["data"]["request_id"] = sr_match.group(1).upper() if sr_match else query.strip().upper()

            elif current_step == "COLLECT_LOCATION":
                if any(k in lower for k in ["gps", "auto", "detect", "current location"]):
                    flow["data"]["service_location"] = "Ward 4, Green Park (Auto GPS: 17.4485° N, 78.3908° E)"
                    flow["data"]["latitude"] = 17.4485
                    flow["data"]["longitude"] = 78.3908
                else:
                    flow["data"]["service_location"] = query.strip()

            elif current_step == "COLLECT_PRIORITY":
                if "critical" in lower: flow["data"]["priority"] = "Critical"
                elif "high" in lower: flow["data"]["priority"] = "High"
                elif "low" in lower: flow["data"]["priority"] = "Low"
                else: flow["data"]["priority"] = "Medium"

            elif current_step == "COLLECT_DESCRIPTION":
                flow["data"]["description"] = query.strip()

            elif current_step == "CONFIRMATION":
                if any(k in lower for k in ["confirm", "yes", "submit", "proceed", "lodge"]):
                    # Commit to MongoDB
                    d = flow["data"]
                    latest = db.complaints.find_one(sort=[("complaint_id", -1)])
                    next_num = 251
                    if latest and latest.get("complaint_id"):
                        try:
                            num = int(str(latest["complaint_id"]).replace("CMP", ""))
                            next_num = num + 1
                        except Exception:
                            pass
                    complaint_id = f"CMP{str(next_num).zfill(6)}"
                    today_iso = datetime.now().strftime("%Y-%m-%d")
                    valid_utilities = ["Electricity", "Water", "Gas", "Telecom", "Solid Waste"]
                    valid_utilities = ["Electricity", "Water", "Gas", "Telecom", "Solid Waste"]
                    utility = d.get("utility", "Electricity")
                    if utility not in valid_utilities:
                        utility = "Electricity"
                    if utility not in valid_utilities:
                        utility = "Electricity"
                    department = f"{utility} Department"
                    
                    doc = {
                        "complaint_id": complaint_id,
                        "customer_id": user_id,
                        "request_id": d.get("request_id") or "SR000001",
                        "utility": utility,
                        "department": department,
                        "category": d.get("category", "Billing Dispute"),
                        "description": d.get("description", "Grievance submitted via chatbot"),
                        "status": "Submitted",
                        "priority": d.get("priority", "Medium"),
                        "created_at": today_iso,
                        "updated_at": today_iso,
                        "service_location": d.get("service_location", "Ward 4, Green Park"),
                        "latitude": d.get("latitude", 17.4485),
                        "longitude": d.get("longitude", 78.3908)
                    }
                    db.complaints.insert_one(doc)
                    cls.log_audit(user_id, role, "LODGE_GRIEVANCE_CHATBOT", complaint_id, f"Grievance lodged: {doc['category']}", "SUCCESS")
                    del cls.active_grievance_flows[user_id]

                    return {
                        "reply": (
                            f"✅ **Grievance Lodged Successfully!**\n\n"
                            f"• **Complaint ID:** `{complaint_id}`\n"
                            f"• **Status:** **Submitted**\n"
                            f"• **Department:** {doc['department']}\n"
                            f"• **Category:** {doc['category']}\n"
                            f"• **Priority:** {doc['priority']}\n"
                            f"• **Assigned Queue:** Awaiting Regional Acceptance & Technical Review\n"
                            f"• **SLA Resolution Target:** 4.5 operational hours\n\n"
                            f"Your grievance is now registered in the official municipal database. It will immediately appear in your queries (e.g. *'Show all pending complaints'*) and in all dashboard statistics."
                        ),
                        "intent": "GRIEVANCE_LODGED",
                        "citations": [
                            {
                                "document_id": "CMS_REGISTRY",
                                "document_name": "MongoDB complaints",
                                "page_number": 1,
                                "text_snippet": f"Inserted {complaint_id} with status Submitted",
                                "confidence": 1.0,
                                "scope": "live_db"
                            }
                        ],
                        "cards": [
                            {
                                "type": "DATA_TABLE",
                                "title": "New Registered Grievance",
                                "total_count": 1,
                                "showing_count": 1,
                                "filter_summary": "Status: Submitted",
                                "rows": [
                                    {
                                        "id": complaint_id,
                                        "utility": doc["utility"],
                                        "status": "Submitted",
                                        "priority": doc["priority"],
                                        "location": doc["service_location"],
                                        "assignee": "Awaiting Acceptance",
                                        "description": doc["description"]
                                    }
                                ]
                            }
                        ],
                        "action_buttons": [
                            {"text": f"Track Complaint: {complaint_id}", "action": "LOOKUP_COMPLAINT", "target": complaint_id},
                            {"text": "List All Complaints", "action": "SEND_MESSAGE", "target": "Please list all complaints"}
                        ],
                        "confidence": 1.0,
                        "latency_ms": int((time.time() - start_time) * 1000)
                    }
                else:
                    return {
                        "reply": "Please reply **Confirm** to lodge this grievance into the municipal database, or **Cancel** to abort.",
                        "intent": "GRIEVANCE_CONFIRMATION",
                        "action_buttons": [
                            {"text": "✅ Confirm & Submit", "action": "SEND_MESSAGE", "target": "Confirm"},
                            {"text": "❌ Cancel", "action": "SEND_MESSAGE", "target": "Cancel"}
                        ],
                        "confidence": 1.0,
                        "latency_ms": int((time.time() - start_time) * 1000)
                    }

        # Next step determination
        d = flow["data"]
        if "utility" not in d:
            flow["step"] = "COLLECT_UTILITY"
            return {
                "reply": (
                    "I will guide you through lodging your official utility grievance step-by-step.\n\n"
                    "**Step 1 of 6: Target Utility Department**\n"
                    "Which utility department does this grievance concern?\n"
                    "• Electricity\n"
                    "• Water\n"
                    "• Gas\n"
                    "• Telecom\n"
                    "• Solid Waste"
                ),
                "intent": "GRIEVANCE_COLLECT_UTILITY",
                "action_buttons": [
                    {"text": "Electricity", "action": "SEND_MESSAGE", "target": "Electricity"},
                    {"text": "Water", "action": "SEND_MESSAGE", "target": "Water"},
                    {"text": "Gas", "action": "SEND_MESSAGE", "target": "Gas"},
                    {"text": "Telecom", "action": "SEND_MESSAGE", "target": "Telecom"},
                    {"text": "Solid Waste", "action": "SEND_MESSAGE", "target": "Solid Waste"}
                ],
                "confidence": 1.0,
                "latency_ms": int((time.time() - start_time) * 1000)
            }

        if "category" not in d:
            flow["step"] = "COLLECT_CATEGORY"
            return {
                "reply": (
                    f"Selected Utility: **{d['utility']}**\n\n"
                    "**Step 2 of 6: Grievance Category**\n"
                    "What is the category of your complaint?\n"
                    "• Billing Dispute\n"
                    "• Service Outage\n"
                    "• Low Pressure / Voltage Sag\n"
                    "• Frequent Disconnection\n"
                    "• Meter Issue / Tampering"
                ),
                "intent": "GRIEVANCE_COLLECT_CATEGORY",
                "action_buttons": [
                    {"text": "Billing Dispute", "action": "SEND_MESSAGE", "target": "Billing Dispute"},
                    {"text": "Service Outage", "action": "SEND_MESSAGE", "target": "Service Outage"},
                    {"text": "Voltage Fluctuation", "action": "SEND_MESSAGE", "target": "Voltage Fluctuation"},
                    {"text": "Low Pressure", "action": "SEND_MESSAGE", "target": "Low Pressure"},
                    {"text": "Meter Issue", "action": "SEND_MESSAGE", "target": "Meter Issue"}
                ],
                "confidence": 1.0,
                "latency_ms": int((time.time() - start_time) * 1000)
            }

        if "request_id" not in d:
            flow["step"] = "COLLECT_REQUEST_ID"
            return {
                "reply": (
                    f"Category: **{d['category']}**\n\n"
                    "**Step 3 of 6: Linked Service Request ID (Optional)**\n"
                    "Is there an existing Service Request ID associated with this issue (e.g. `SR10245`)?\n"
                    "Type your request ID, or click **None** to continue."
                ),
                "intent": "GRIEVANCE_COLLECT_REQUEST_ID",
                "action_buttons": [
                    {"text": "None (New Issue)", "action": "SEND_MESSAGE", "target": "None"}
                ],
                "confidence": 1.0,
                "latency_ms": int((time.time() - start_time) * 1000)
            }

        if "service_location" not in d:
            flow["step"] = "COLLECT_LOCATION"
            return {
                "reply": (
                    "**Step 4 of 6: Incident Location**\n"
                    "Where did the issue occur? You can type your ward/premises (e.g. `Ward 4, Green Park`) or click **📍 Auto-Detect GPS**."
                ),
                "intent": "GRIEVANCE_COLLECT_LOCATION",
                "action_buttons": [
                    {"text": "📍 Auto-Detect GPS", "action": "SEND_MESSAGE", "target": "GPS"},
                    {"text": "Ward 4, Green Park", "action": "SEND_MESSAGE", "target": "Ward 4, Green Park"},
                    {"text": "Ward 11, Lakeview", "action": "SEND_MESSAGE", "target": "Ward 11, Lakeview"}
                ],
                "confidence": 1.0,
                "latency_ms": int((time.time() - start_time) * 1000)
            }

        if "priority" not in d:
            flow["step"] = "COLLECT_PRIORITY"
            return {
                "reply": (
                    f"Location: **{d['service_location']}**\n\n"
                    "**Step 5 of 6: Urgency & Severity**\n"
                    "What is the priority level for this grievance?\n"
                    "• **Low** — Inquiry / slight variance\n"
                    "• **Medium** — Standard dispute or quality issue\n"
                    "• **High** — Severe voltage fluctuation or disruption\n"
                    "• **Critical** — Hazardous condition / complete blackout"
                ),
                "intent": "GRIEVANCE_COLLECT_PRIORITY",
                "action_buttons": [
                    {"text": "Medium", "action": "SEND_MESSAGE", "target": "Medium"},
                    {"text": "High", "action": "SEND_MESSAGE", "target": "High"},
                    {"text": "Critical", "action": "SEND_MESSAGE", "target": "Critical"},
                    {"text": "Low", "action": "SEND_MESSAGE", "target": "Low"}
                ],
                "confidence": 1.0,
                "latency_ms": int((time.time() - start_time) * 1000)
            }

        if "description" not in d:
            flow["step"] = "COLLECT_DESCRIPTION"
            return {
                "reply": (
                    f"Priority: **{d['priority']}**\n\n"
                    "**Step 6 of 6: Detailed Description**\n"
                    "Please provide a clear description of the problem (e.g. meter reading jumped unexpectedly, low pressure for 3 days, etc.):"
                ),
                "intent": "GRIEVANCE_COLLECT_DESCRIPTION",
                "action_buttons": [],
                "confidence": 1.0,
                "latency_ms": int((time.time() - start_time) * 1000)
            }

        # All fields collected -> Show confirmation summary
        flow["step"] = "CONFIRMATION"
        return {
            "reply": (
                "### 📋 Grievance Submission Summary\n"
                "Please review the grievance details before submitting to the municipal dispatch desk:\n\n"
                f"• **Target Utility:** {d['utility']}\n"
                f"• **Grievance Category:** {d['category']}\n"
                f"• **Linked Request ID:** {d.get('request_id') or 'None'}\n"
                f"• **Incident Location:** {d['service_location']}\n"
                f"• **Urgency Level:** **{d['priority']}**\n"
                f"• **Detailed Description:** {d['description']}\n\n"
                "Reply **Confirm** to lodge this grievance, or **Cancel** to abort."
            ),
            "intent": "GRIEVANCE_CONFIRMATION",
            "action_buttons": [
                {"text": "✅ Confirm & Submit", "action": "SEND_MESSAGE", "target": "Confirm"},
                {"text": "❌ Cancel", "action": "SEND_MESSAGE", "target": "Cancel"}
            ],
            "confidence": 1.0,
            "latency_ms": int((time.time() - start_time) * 1000)
        }

    @classmethod
    def handle_conversational_service_request(cls, query: str, lower: str, user_id: str, role: str, start_time: float) -> Optional[Dict[str, Any]]:
        db = get_database()

        # 1. Cancellation or Intent Switch check
        if any(k in lower for k in ["cancel", "abort", "exit", "stop", "restart", "nevermind"]):
            if user_id in cls.active_service_request_flows:
                del cls.active_service_request_flows[user_id]
            cls.log_audit(user_id, role, "CANCEL_SERVICE_REQUEST_FLOW", "chatbot", "Cancelled service request flow", "CANCELLED")
            return {
                "reply": "❌ Service request application has been cancelled. How else can I assist you with your utility services?",
                "intent": "SERVICE_REQUEST_CANCELLED",
                "citations": [],
                "cards": [],
                "action_buttons": [
                    {"text": "⚡ Apply for New Connection", "action": "SEND_MESSAGE", "target": "Apply for a new connection"},
                    {"text": "📝 Name Ownership Transfer", "action": "SEND_MESSAGE", "target": "Name ownership transfer"},
                    {"text": "⏸️ Temporary Disconnection", "action": "SEND_MESSAGE", "target": "Temporary disconnection"}
                ],
                "confidence": 1.0,
                "latency_ms": int((time.time() - start_time) * 1000)
            }

        # If user entered an intent for a grievance or tracking, abort service request flow and allow top-level routing
        is_grievance_intent = any(k in lower for k in [
            "lodge grievance", "lodge a grievance", "file a complaint", "file complaint",
            "lodge complaint", "lodge a complaint", "register complaint", "i want to file a complaint",
            "i want to lodge a grievance", "lodge a new grievance", "file a new grievance",
            "report a grievance", "submit a complaint", "i need to complain"
        ])
        is_tracking_intent = any(k in lower for k in [
            "track my request", "track request", "my requests", "request status", "ticket status",
            "show all pending complaints", "list all complaints", "please list all complaints",
            "my complaints", "complaint status", "check complaint", "track complaint"
        ])
        if (is_grievance_intent or is_tracking_intent) and user_id in cls.active_service_request_flows:
            del cls.active_service_request_flows[user_id]
            return None

        flow = cls.active_service_request_flows.get(user_id)
        if not flow:
            flow = {"step": "COLLECT_REQUEST_TYPE", "data": {}}
            cls.active_service_request_flows[user_id] = flow

            # Pre-extract application type
            if any(k in lower for k in ["new connection", "add connection", "new electric", "new power", "new water", "new gas", "add a new connection"]):
                flow["data"]["request_type"] = "New Connection"
            elif any(k in lower for k in ["name transfer", "ownership transfer", "change name", "ownership"]):
                flow["data"]["request_type"] = "Name / Ownership Transfer"
            elif any(k in lower for k in ["temporary disconnection", "temporary disconnect", "disconnect temporarily", "pause connection", "suspend connection"]):
                flow["data"]["request_type"] = "Temporary Disconnection"
            elif any(k in lower for k in ["load change", "tariff upgrade", "change load", "increase load", "upgrade load"]):
                flow["data"]["request_type"] = "Load Change / Tariff Upgrade"
            elif any(k in lower for k in ["meter inspection", "meter testing", "test meter", "check meter"]):
                flow["data"]["request_type"] = "Meter Inspection & Testing"

            # Pre-extract utility
            if any(k in lower for k in ["electricity", "power", "electric"]): flow["data"]["utility"] = "Electricity"
            elif any(k in lower for k in ["water", "sewage", "pipeline"]): flow["data"]["utility"] = "Water"
            elif "gas" in lower: flow["data"]["utility"] = "Gas"
            elif any(k in lower for k in ["telecom", "broadband", "fiber", "internet"]): flow["data"]["utility"] = "Telecom"
            elif any(k in lower for k in ["waste", "sanitation", "garbage"]): flow["data"]["utility"] = "Solid Waste"

            # Pre-extract ward / location
            ward_match = re.search(r'\b(ward\s*\d+)\b', lower)
            if ward_match: flow["data"]["service_location"] = ward_match.group(1).title()

            # Pre-extract priority
            if "critical" in lower: flow["data"]["priority"] = "Critical"
            elif "high" in lower: flow["data"]["priority"] = "High"
            elif "low" in lower: flow["data"]["priority"] = "Low"
            elif "medium" in lower: flow["data"]["priority"] = "Medium"
        else:
            # Check if user clicked a service request category chip to switch type
            if any(k in lower for k in ["new connection", "add a new connection", "add connection", "apply for a new connection"]):
                flow["data"]["request_type"] = "New Connection"
            elif any(k in lower for k in ["name transfer", "ownership transfer", "change name", "ownership"]):
                flow["data"]["request_type"] = "Name / Ownership Transfer"
            elif any(k in lower for k in ["temporary disconnection", "temporary disconnect", "disconnect temporarily", "pause connection"]):
                flow["data"]["request_type"] = "Temporary Disconnection"
            elif any(k in lower for k in ["load change", "tariff upgrade", "change load", "increase load"]):
                flow["data"]["request_type"] = "Load Change / Tariff Upgrade"
            elif any(k in lower for k in ["meter inspection", "meter testing", "test meter", "check meter"]):
                flow["data"]["request_type"] = "Meter Inspection & Testing"

            current_step = flow.get("step")
            if current_step == "COLLECT_REQUEST_TYPE":
                if any(k in lower for k in ["new connection", "new", "1"]): flow["data"]["request_type"] = "New Connection"
                elif any(k in lower for k in ["name", "ownership", "transfer", "2"]): flow["data"]["request_type"] = "Name / Ownership Transfer"
                elif any(k in lower for k in ["temporary", "disconnect", "disconnection", "3"]): flow["data"]["request_type"] = "Temporary Disconnection"
                elif any(k in lower for k in ["load", "tariff", "upgrade", "4"]): flow["data"]["request_type"] = "Load Change / Tariff Upgrade"
                elif any(k in lower for k in ["meter", "inspection", "testing", "5"]): flow["data"]["request_type"] = "Meter Inspection & Testing"
                else: flow["data"]["request_type"] = query.strip()

            elif current_step == "COLLECT_UTILITY":
                if any(k in lower for k in ["electricity", "power", "electric", "current", "grid"]): flow["data"]["utility"] = "Electricity"
                elif any(k in lower for k in ["water", "sewage", "pipeline", "drainage", "aqua"]): flow["data"]["utility"] = "Water"
                elif "gas" in lower: flow["data"]["utility"] = "Gas"
                elif any(k in lower for k in ["telecom", "broadband", "fiber", "internet", "phone"]): flow["data"]["utility"] = "Telecom"
                elif any(k in lower for k in ["waste", "sanitation", "garbage", "trash", "cleaning"]): flow["data"]["utility"] = "Solid Waste"
                else: flow["data"]["utility"] = "Electricity"

            elif current_step == "COLLECT_LOCATION":
                if any(k in lower for k in ["gps", "auto", "detect", "current location"]):
                    flow["data"]["service_location"] = "Ward 12, Tech Zone (Auto GPS: 17.4485° N, 78.3908° E)"
                    flow["data"]["latitude"] = 17.4485
                    flow["data"]["longitude"] = 78.3908
                else:
                    flow["data"]["service_location"] = query.strip()

            elif current_step == "COLLECT_DETAILS":
                flow["data"]["description"] = query.strip()

            elif current_step == "COLLECT_PRIORITY":
                if "critical" in lower: flow["data"]["priority"] = "Critical"
                elif "high" in lower: flow["data"]["priority"] = "High"
                elif "low" in lower: flow["data"]["priority"] = "Low"
                else: flow["data"]["priority"] = "Medium"

            elif current_step == "CONFIRMATION":
                if any(k in lower for k in ["confirm", "yes", "submit", "proceed", "apply"]):
                    d = flow["data"]
                    # Atomic sequence generation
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
                    valid_utilities = ["Electricity", "Water", "Gas", "Telecom", "Solid Waste"]
                    valid_utilities = ["Electricity", "Water", "Gas", "Telecom", "Solid Waste"]
                    utility = d.get("utility", "Electricity")
                    if utility not in valid_utilities:
                        utility = "Electricity"
                    if utility not in valid_utilities:
                        utility = "Electricity"
                    department = f"{utility} Department"
                    req_type = d.get("request_type", "New Connection")

                    doc = {
                        "request_id": request_id,
                        "customer_id": user_id,
                        "utility": utility,
                        "department": department,
                        "request_type": req_type,
                        "status": "Submitted",
                        "priority": d.get("priority", "Medium"),
                        "created_at": now,
                        "updated_at": now,
                        "service_location": d.get("service_location", "Ward 12, Tech Zone"),
                        "latitude": d.get("latitude", 17.4482),
                        "longitude": d.get("longitude", 78.3845),
                        "description": d.get("description", f"Application for {req_type}"),
                        "assigned_staff_id": "EMP0001",
                        "technician_name": "Rajesh Kumar (Lead Technician)",
                        "technician_phone": "+91 98480 22319",
                        "technician_status": "En Route",
                        "technician_lat": 17.4602,
                        "technician_lng": 78.3925,
                        "technician_eta_mins": 14,
                        "technician_distance_km": 1.8
                    }
                    db.service_requests.insert_one(doc)
                    cls.log_audit(user_id, role, "CREATE_SERVICE_REQUEST_CHATBOT", request_id, f"Created {req_type} via chatbot", "SUCCESS")
                    del cls.active_service_request_flows[user_id]

                    return {
                        "reply": (
                            f"✅ **Service Request Submitted Successfully!**\n\n"
                            f"• **Request ID:** `{request_id}`\n"
                            f"• **Application Type:** **{req_type}**\n"
                            f"• **Utility Sector:** {utility}\n"
                            f"• **Department:** {department}\n"
                            f"• **Initial Status:** **Submitted** (Awaiting Regional Intake)\n"
                            f"• **Premises Location:** {doc['service_location']}\n"
                            f"• **Priority:** {doc['priority']}\n"
                            f"• **Assigned Field Engineer:** {doc['technician_name']} ({doc['technician_phone']})\n"
                            f"• **Telemetry Status:** En Route · ETA {doc['technician_eta_mins']} mins ({doc['technician_distance_km']} km away)\n\n"
                            f"Your application has been registered in the municipal database. It is immediately available across all your queries and in all dashboard statistics."
                        ),
                        "intent": "SERVICE_REQUEST_SUBMITTED",
                        "citations": [
                            {
                                "document_id": "CRM_REGISTRY",
                                "document_name": "MongoDB service_requests",
                                "page_number": 1,
                                "text_snippet": f"Inserted {request_id} ({req_type}) with status Submitted",
                                "confidence": 1.0,
                                "scope": "live_db"
                            }
                        ],
                        "cards": [
                            {
                                "type": "DATA_TABLE",
                                "title": "New Registered Service Request",
                                "total_count": 1,
                                "showing_count": 1,
                                "filter_summary": f"Type: {req_type}, Status: Submitted",
                                "rows": [
                                    {
                                        "id": request_id,
                                        "utility": utility,
                                        "status": "Submitted",
                                        "priority": doc["priority"],
                                        "location": doc["service_location"],
                                        "assignee": doc["technician_name"],
                                        "description": doc["description"]
                                    }
                                ]
                            }
                        ],
                        "action_buttons": [
                            {"text": f"Track Request: {request_id}", "action": "SEND_MESSAGE", "target": f"Track request {request_id}"},
                            {"text": "View My Requests", "action": "SEND_MESSAGE", "target": "Track my request"},
                            {"text": "Apply for Another Service", "action": "SEND_MESSAGE", "target": "Apply for a service"}
                        ],
                        "confidence": 1.0,
                        "latency_ms": int((time.time() - start_time) * 1000)
                    }
                else:
                    return {
                        "reply": "Please reply **Confirm** to submit this application to the municipal utility desk, or **Cancel** to abort.",
                        "intent": "SERVICE_REQUEST_CONFIRMATION",
                        "action_buttons": [
                            {"text": "✅ Confirm & Submit", "action": "SEND_MESSAGE", "target": "Confirm"},
                            {"text": "❌ Cancel", "action": "SEND_MESSAGE", "target": "Cancel"}
                        ],
                        "confidence": 1.0,
                        "latency_ms": int((time.time() - start_time) * 1000)
                    }

        # Step prompts
        d = flow["data"]
        if "request_type" not in d:
            flow["step"] = "COLLECT_REQUEST_TYPE"
            return {
                "reply": (
                    "I will guide you step-by-step through submitting your official utility application.\n\n"
                    "**Step 1 of 5: Application Type**\n"
                    "What service would you like to apply for?\n"
                    "1. **New Connection** (New premises power/water/gas hookup)\n"
                    "2. **Name / Ownership Transfer** (Transfer connection to new legal owner)\n"
                    "3. **Temporary Disconnection** (Temporary suspension during renovation/travel)\n"
                    "4. **Load Change / Tariff Upgrade** (Change approved kW load or tariff category)\n"
                    "5. **Meter Inspection & Testing** (Test calibration or inspect faulty meter)"
                ),
                "intent": "SR_COLLECT_TYPE",
                "action_buttons": [
                    {"text": "⚡ New Connection", "action": "SEND_MESSAGE", "target": "New Connection"},
                    {"text": "📝 Name / Ownership Transfer", "action": "SEND_MESSAGE", "target": "Name Ownership Transfer"},
                    {"text": "⏸️ Temporary Disconnection", "action": "SEND_MESSAGE", "target": "Temporary Disconnection"},
                    {"text": "📈 Load Change / Upgrade", "action": "SEND_MESSAGE", "target": "Load Change"},
                    {"text": "🔍 Meter Inspection", "action": "SEND_MESSAGE", "target": "Meter Inspection"}
                ],
                "confidence": 1.0,
                "latency_ms": int((time.time() - start_time) * 1000)
            }

        if "utility" not in d:
            flow["step"] = "COLLECT_UTILITY"
            return {
                "reply": (
                    f"Application Type: **{d['request_type']}**\n\n"
                    "**Step 2 of 5: Utility Sector**\n"
                    "Which utility department does this request apply to?\n"
                    "• **Electricity**\n"
                    "• **Water**\n"
                    "• **Gas**\n"
                    "• **Telecom**\n"
                    "• **Solid Waste**"
                ),
                "intent": "SR_COLLECT_UTILITY",
                "action_buttons": [
                    {"text": "Electricity", "action": "SEND_MESSAGE", "target": "Electricity"},
                    {"text": "Water", "action": "SEND_MESSAGE", "target": "Water"},
                    {"text": "Gas", "action": "SEND_MESSAGE", "target": "Gas"},
                    {"text": "Telecom", "action": "SEND_MESSAGE", "target": "Telecom"},
                    {"text": "Solid Waste", "action": "SEND_MESSAGE", "target": "Solid Waste"}
                ],
                "confidence": 1.0,
                "latency_ms": int((time.time() - start_time) * 1000)
            }

        if "service_location" not in d:
            flow["step"] = "COLLECT_LOCATION"
            return {
                "reply": (
                    f"Utility Sector: **{d['utility']}** ({d['request_type']})\n\n"
                    "**Step 3 of 5: Premises Location & Ward**\n"
                    "Please enter the premises address or ward (e.g. `Ward 12, Tech Zone`), or click **📍 Auto-Detect GPS** below:"
                ),
                "intent": "SR_COLLECT_LOCATION",
                "action_buttons": [
                    {"text": "📍 Auto-Detect GPS", "action": "SEND_MESSAGE", "target": "GPS"},
                    {"text": "Ward 12, Tech Zone", "action": "SEND_MESSAGE", "target": "Ward 12, Tech Zone"},
                    {"text": "Ward 4, Green Park", "action": "SEND_MESSAGE", "target": "Ward 4, Green Park"}
                ],
                "confidence": 1.0,
                "latency_ms": int((time.time() - start_time) * 1000)
            }

        if "description" not in d:
            flow["step"] = "COLLECT_DETAILS"
            req_t = d["request_type"]
            prompt_text = "Please enter the application details:"
            if req_t == "New Connection":
                prompt_text = "Please specify required capacity/load (e.g. *Residential 5kW single-phase* or *Commercial 15kW*), property type, and intended purpose:"
            elif req_t == "Name / Ownership Transfer":
                prompt_text = "Please provide the Existing Consumer ID and the New Legal Owner's Full Name (e.g., *Consumer #EL-90214, New Owner: Sunita Devi, deed registered 2026*):"
            elif req_t == "Temporary Disconnection":
                prompt_text = "Please specify your Consumer Number, duration needed (e.g., *3 months*), and reason (e.g., *Home renovation, preserve meter security*):"
            elif req_t == "Load Change / Tariff Upgrade":
                prompt_text = "Please provide your Consumer Number, existing sanctioned load, and requested new load in kW (e.g., *Consumer #EL-44011, Upgrade from 3kW to 8kW commercial*):"
            elif req_t == "Meter Inspection & Testing":
                prompt_text = "Please provide your Meter Number and reason for inspection (e.g., *Meter #MTR-8842, Display erratic/fast recording suspected*):"

            return {
                "reply": (
                    f"Location: **{d['service_location']}**\n\n"
                    f"**Step 4 of 5: Application Details ({req_t})**\n"
                    f"{prompt_text}"
                ),
                "intent": "SR_COLLECT_DETAILS",
                "action_buttons": [
                    {"text": "🏠 3kW Single-Phase (1 Floor)", "action": "SEND_MESSAGE", "target": "Residential 3kW single-phase 1-floor connection"},
                    {"text": "⚡ 5kW Single-Phase", "action": "SEND_MESSAGE", "target": "Residential 5kW single-phase connection"},
                    {"text": "🏢 15kW Three-Phase", "action": "SEND_MESSAGE", "target": "Commercial 15kW three-phase connection"}
                ] if req_t == "New Connection" else [],
                "confidence": 1.0,
                "latency_ms": int((time.time() - start_time) * 1000)
            }

        if "priority" not in d:
            flow["step"] = "COLLECT_PRIORITY"
            return {
                "reply": (
                    "**Step 5 of 5: Priority Level**\n"
                    "Select priority urgency for this application:\n"
                    "• **Medium** — Standard processing window\n"
                    "• **High** — Urgent commercial commissioning\n"
                    "• **Critical** — Essential public / healthcare service\n"
                    "• **Low** — Routine scheduled request"
                ),
                "intent": "SR_COLLECT_PRIORITY",
                "action_buttons": [
                    {"text": "Medium", "action": "SEND_MESSAGE", "target": "Medium"},
                    {"text": "High", "action": "SEND_MESSAGE", "target": "High"},
                    {"text": "Critical", "action": "SEND_MESSAGE", "target": "Critical"},
                    {"text": "Low", "action": "SEND_MESSAGE", "target": "Low"}
                ],
                "confidence": 1.0,
                "latency_ms": int((time.time() - start_time) * 1000)
            }

        # Confirmation step
        flow["step"] = "CONFIRMATION"
        return {
            "reply": (
                "### 📋 Application Submission Summary\n"
                "Please review your service request details before final submission:\n\n"
                f"• **Application Type:** **{d['request_type']}**\n"
                f"• **Utility Sector:** {d['utility']}\n"
                f"• **Premises Location:** {d['service_location']}\n"
                f"• **Application Details:** {d['description']}\n"
                f"• **Priority:** **{d['priority']}**\n\n"
                "Reply **Confirm** to lodge this application, or **Cancel** to abort."
            ),
            "intent": "SR_CONFIRMATION",
            "action_buttons": [
                {"text": "✅ Confirm & Submit", "action": "SEND_MESSAGE", "target": "Confirm"},
                {"text": "❌ Cancel", "action": "SEND_MESSAGE", "target": "Cancel"}
            ],
            "confidence": 1.0,
            "latency_ms": int((time.time() - start_time) * 1000)
        }

    @classmethod
    def handle_employee_action(cls, query: str, lower: str, user_id: str, role: str, start_time: float) -> Optional[Dict[str, Any]]:
        db = get_database()

        # Check if the query is an employee operational command
        sr_match = re.search(r'\b(SR\d{5,6})\b', query, re.IGNORECASE)
        cmp_match = re.search(r'\b(CMP\d{5,6})\b', query, re.IGNORECASE)
        inc_match = re.search(r'\b(INC\d{3,6})\b', query, re.IGNORECASE)

        has_action_verb = any(v in lower for v in [
            "accept", "assign", "resolve", "complete", "dispatch", "close", "reassign",
            "mark", "progress", "in progress", "update", "set", "arrived", "en route"
        ])

        is_employee_cmd = any(lower.startswith(k) or f" {k} " in f" {lower} " for k in [
            "accept request", "accept ticket", "accept and assign", "assign ticket", "assign request",
            "assign technician", "assign to", "mark request", "mark ticket", "mark sr", "resolve request", "resolve ticket",
            "complete request", "close request", "accept complaint", "resolve complaint", "resolve incident", "mark incident",
            "arrived at site", "mark arrived"
        ])

        if not (is_employee_cmd or (has_action_verb and (sr_match or cmp_match or inc_match))):
            return None

        # RBAC Check: Employee, Technician, or Administrator role required
        if role not in ["Employee", "Technician", "Administrator"]:
            cls.log_audit(user_id, role, "EMPLOYEE_ACTION_RBAC_DENIED", "operations", query, "DENIED")
            return {
                "reply": (
                    "🔒 **Access Restricted by RBAC**:\n\n"
                    "Accepting service requests, dispatching field crews, and updating incident statuses are restricted to **Utility Employees**, **Field Technicians**, and **System Administrators**.\n\n"
                    "Please switch to an Employee (Priya Singh), Technician (Rajesh Kumar), or Administrator (Amit Kumar) persona to perform field/operations actions."
                ),
                "intent": "RBAC_RESTRICTED",
                "citations": [],
                "cards": [],
                "action_buttons": [
                    {"text": "Track My Requests", "action": "SEND_MESSAGE", "target": "Track my request"},
                    {"text": "Lodge a Grievance", "action": "SEND_MESSAGE", "target": "I want to lodge a grievance"}
                ],
                "security_alert": True,
                "confidence": 1.0,
                "latency_ms": int((time.time() - start_time) * 1000)
            }

        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        # ---------------------------------------------------------
        # Case A: Service Request Actions (Accept / Assign / Resolve)
        # ---------------------------------------------------------
        if sr_match:
            req_id = sr_match.group(1).upper()
            req = db.service_requests.find_one({"request_id": req_id})
            if not req:
                return {
                    "reply": f"❌ Service request **{req_id}** was not found in the database.",
                    "intent": "EMPLOYEE_ACTION_NOT_FOUND",
                    "citations": [],
                    "cards": [],
                    "action_buttons": [
                        {"text": "Show Tickets Awaiting Acceptance", "action": "SEND_MESSAGE", "target": "Show tickets awaiting acceptance"}
                    ],
                    "confidence": 1.0,
                    "latency_ms": int((time.time() - start_time) * 1000)
                }

            if "resolve" in lower or "complete" in lower or "close" in lower or "mark completed" in lower:
                db.service_requests.update_one(
                    {"request_id": req_id},
                    {"$set": {
                        "status": "Completed",
                        "technician_status": "Completed",
                        "technician_eta_mins": 0,
                        "technician_distance_km": 0.0,
                        "technician_location": req.get("service_location") or "Customer Premises (Completed)",
                        "gps_updated_at": now_str,
                        "updated_at": now_str
                    }}
                )
                cls.log_audit(user_id, role, "OPERATIONS_RESOLVE_REQUEST_CHATBOT", req_id, "Marked Completed via Chatbot", "SUCCESS")
                return {
                    "reply": (
                        f"✅ **Service Request {req_id} Marked Completed!**\n\n"
                        f"• **Request ID:** `{req_id}`\n"
                        f"• **Utility:** {req.get('utility', 'Electricity')}\n"
                        f"• **New Status:** **Completed / Resolved**\n"
                        f"• **Lead Technician:** {req.get('technician_name', 'Rajesh Kumar')}\n"
                        f"• **Resolution Time:** {now_str}\n\n"
                        f"The ticket has been resolved and closed in Atlas. This update is immediately synchronized across the Employee Dashboard and AI Telemetry summary."
                    ),
                    "intent": "OPERATIONS_REQUEST_RESOLVED",
                    "citations": [{"document_id": "CRM", "document_name": "MongoDB service_requests", "page_number": 1, "text_snippet": f"Updated {req_id} status to Completed", "confidence": 1.0, "scope": "internal"}],
                    "cards": [{
                        "type": "DATA_TABLE",
                        "title": f"Resolved Service Request ({req_id})",
                        "total_count": 1,
                        "showing_count": 1,
                        "filter_summary": "Status: Completed",
                        "rows": [{
                            "id": req_id,
                            "utility": req.get("utility", "Electricity"),
                            "status": "Completed",
                            "priority": req.get("priority", "Medium"),
                            "location": req.get("service_location", "Municipal Ward"),
                            "assignee": req.get("technician_name", "Rajesh Kumar"),
                            "description": req.get("description", "Work completed")
                        }]
                    }],
                    "action_buttons": [
                        {"text": "Show Tickets Awaiting Acceptance", "action": "SEND_MESSAGE", "target": "Show tickets awaiting acceptance"},
                        {"text": "List All Resolved Cases", "action": "SEND_MESSAGE", "target": "List all successfully resolved cases"}
                    ],
                    "confidence": 1.0,
                    "latency_ms": int((time.time() - start_time) * 1000)
                }

            if "in progress" in lower or "dispatch" in lower or "arrived" in lower:
                is_arrived = "arrived" in lower
                tech_stat = "Arrived at Site" if is_arrived else "Arrived at Site"
                update_payload = {
                    "status": "In Progress",
                    "technician_status": tech_stat,
                    "gps_updated_at": now_str,
                    "updated_at": now_str
                }
                if is_arrived:
                    update_payload["technician_eta_mins"] = 0
                    update_payload["technician_distance_km"] = 0.0
                    update_payload["technician_location"] = req.get("service_location") or "Customer Premises (On Site)"
                    if req.get("latitude") is not None:
                        update_payload["technician_lat"] = req.get("latitude")
                    if req.get("longitude") is not None:
                        update_payload["technician_lng"] = req.get("longitude")
                db.service_requests.update_one(
                    {"request_id": req_id},
                    {"$set": update_payload}
                )
                cls.log_audit(user_id, role, "OPERATIONS_IN_PROGRESS_CHATBOT", req_id, "Marked In Progress via Chatbot", "SUCCESS")
                return {
                    "reply": (
                        f"🚀 **Service Request {req_id} Dispatched & In Progress!**\n\n"
                        f"• **Request ID:** `{req_id}`\n"
                        f"• **Status:** **In Progress**\n"
                        f"• **Crew Status:** Arrived at Site\n"
                        f"• **Lead Technician:** {req.get('technician_name', 'Rajesh Kumar')}\n"
                        f"• **Location:** {req.get('service_location', 'N/A')}\n\n"
                        f"Field crew has been dispatched on-site. Telemetry is active."
                    ),
                    "intent": "OPERATIONS_REQUEST_IN_PROGRESS",
                    "citations": [{"document_id": "CRM", "document_name": "MongoDB service_requests", "page_number": 1, "text_snippet": f"Updated {req_id} status to In Progress", "confidence": 1.0, "scope": "internal"}],
                    "cards": [{
                        "type": "DATA_TABLE",
                        "title": f"In-Progress Service Request ({req_id})",
                        "total_count": 1,
                        "showing_count": 1,
                        "filter_summary": "Status: In Progress",
                        "rows": [{
                            "id": req_id,
                            "utility": req.get("utility", "Electricity"),
                            "status": "In Progress",
                            "priority": req.get("priority", "Medium"),
                            "location": req.get("service_location", "Municipal Ward"),
                            "assignee": req.get("technician_name", "Rajesh Kumar"),
                            "description": req.get("description", "Crew dispatched")
                        }]
                    }],
                    "action_buttons": [
                        {"text": f"Mark Completed: {req_id}", "action": "SEND_MESSAGE", "target": f"Mark {req_id} as completed"},
                        {"text": "Show All Assigned Cases", "action": "SEND_MESSAGE", "target": "What are the currently assigned cases?"}
                    ],
                    "confidence": 1.0,
                    "latency_ms": int((time.time() - start_time) * 1000)
                }

            # Assign / Accept
            assign_match = re.search(r'(?:to|assign(?:ed)?)\s+([A-Z][a-z]+(?:\s+[A-Z][a-z]+)?)', query)
            tech_candidate = assign_match.group(1).strip() if assign_match and not any(k in assign_match.group(1).lower() for k in ["request", "ticket", "in progress", "resolved", "completed"]) else None

            target_tech = tech_candidate or req.get("technician_name") or "Rajesh Kumar"
            full_tech_name = target_tech
            tech_phone = "+91 98480 22319"
            if "rajesh" in target_tech.lower():
                full_tech_name = "Rajesh Kumar (Lead Line Technician)"
                tech_phone = "+91 98480 22319"
            elif "suresh" in target_tech.lower():
                full_tech_name = "Suresh Rao (Water Pipeline Specialist)"
                tech_phone = "+91 98480 33412"
            elif "anil" in target_tech.lower():
                full_tech_name = "Anil Sharma (Gas Infrastructure Lead)"
                tech_phone = "+91 98480 44521"

            db.service_requests.update_one(
                {"request_id": req_id},
                {"$set": {
                    "status": "Assigned",
                    "technician_name": full_tech_name,
                    "technician_phone": tech_phone,
                    "technician_status": "En Route",
                    "updated_at": now_str
                }}
            )
            cls.log_audit(user_id, role, "OPERATIONS_ACCEPT_ASSIGN_CHATBOT", req_id, f"Accepted and assigned to {full_tech_name}", "SUCCESS")
            return {
                "reply": (
                    f"✅ **Service Request {req_id} Accepted & Technician Assigned!**\n\n"
                    f"• **Request ID:** `{req_id}`\n"
                    f"• **Application Type:** {req.get('request_type', 'Service Application')}\n"
                    f"• **Utility:** {req.get('utility', 'Electricity')}\n"
                    f"• **Status:** **Assigned** (Transitioned from *Submitted*)\n"
                    f"• **Assigned Field Technician:** **{full_tech_name}**\n"
                    f"• **Contact:** `{tech_phone}`\n"
                    f"• **Scheduled Window:** Immediate Dispatch (En Route)\n"
                    f"• **Premises Location:** {req.get('service_location', 'Municipal Ward')}\n\n"
                    f"Work order created. This ticket has moved out of 'Awaiting Acceptance' into the 'Assigned' queue in real-time."
                ),
                "intent": "OPERATIONS_REQUEST_ACCEPTED",
                "citations": [{"document_id": "CRM", "document_name": "MongoDB service_requests", "page_number": 1, "text_snippet": f"Updated {req_id} status to Assigned, Technician: {full_tech_name}", "confidence": 1.0, "scope": "internal"}],
                "cards": [{
                    "type": "DATA_TABLE",
                    "title": f"Assigned Work Order ({req_id})",
                    "total_count": 1,
                    "showing_count": 1,
                    "filter_summary": "Status: Assigned",
                    "rows": [{
                        "id": req_id,
                        "utility": req.get("utility", "Electricity"),
                        "status": "Assigned",
                        "priority": req.get("priority", "Medium"),
                        "location": req.get("service_location", "Municipal Ward"),
                        "assignee": full_tech_name,
                        "description": req.get("description", "Work order assigned")
                    }]
                }],
                "action_buttons": [
                    {"text": f"Mark In Progress: {req_id}", "action": "SEND_MESSAGE", "target": f"Mark {req_id} as In Progress"},
                    {"text": f"Mark Completed: {req_id}", "action": "SEND_MESSAGE", "target": f"Mark {req_id} as Completed"},
                    {"text": "What are the currently assigned cases?", "action": "SEND_MESSAGE", "target": "What are the currently assigned cases?"}
                ],
                "confidence": 1.0,
                "latency_ms": int((time.time() - start_time) * 1000)
            }

        # ---------------------------------------------------------
        # Case B: Complaint Actions (Accept / Resolve)
        # ---------------------------------------------------------
        if cmp_match:
            cmp_id = cmp_match.group(1).upper()
            cmp_doc = db.complaints.find_one({"complaint_id": cmp_id})
            if not cmp_doc:
                return {
                    "reply": f"❌ Complaint **{cmp_id}** was not found in the database.",
                    "intent": "EMPLOYEE_ACTION_NOT_FOUND",
                    "confidence": 1.0,
                    "latency_ms": int((time.time() - start_time) * 1000)
                }

            if "resolve" in lower or "close" in lower or "completed" in lower:
                db.complaints.update_one(
                    {"complaint_id": cmp_id},
                    {"$set": {
                        "status": "Resolved",
                        "updated_at": now_str,
                        "resolution_notes": "Grievance resolved and verified with consumer by regional operations."
                    }}
                )
                cls.log_audit(user_id, role, "OPERATIONS_RESOLVE_COMPLAINT_CHATBOT", cmp_id, "Resolved via Chatbot", "SUCCESS")
                return {
                    "reply": (
                        f"✅ **Complaint {cmp_id} Successfully Resolved!**\n\n"
                        f"• **Complaint ID:** `{cmp_id}`\n"
                        f"• **Category:** {cmp_doc.get('category', 'Billing Dispute')}\n"
                        f"• **Status:** **Resolved**\n"
                        f"• **Resolution Time:** {now_str}\n\n"
                        f"Grievance closed with SLA compliance."
                    ),
                    "intent": "OPERATIONS_COMPLAINT_RESOLVED",
                    "citations": [{"document_id": "CMS", "document_name": "MongoDB complaints", "page_number": 1, "text_snippet": f"Updated {cmp_id} status to Resolved", "confidence": 1.0, "scope": "internal"}],
                    "cards": [{
                        "type": "DATA_TABLE",
                        "title": f"Resolved Grievance ({cmp_id})",
                        "total_count": 1,
                        "showing_count": 1,
                        "filter_summary": "Status: Resolved",
                        "rows": [{
                            "id": cmp_id,
                            "utility": cmp_doc.get("utility", "Electricity"),
                            "status": "Resolved",
                            "priority": cmp_doc.get("priority", "Medium"),
                            "location": cmp_doc.get("service_location", "Municipal Ward"),
                            "assignee": cmp_doc.get("assigned_officer", "Priya Singh"),
                            "description": cmp_doc.get("description", "Resolved")
                        }]
                    }],
                    "action_buttons": [
                        {"text": "Show All Pending Complaints", "action": "SEND_MESSAGE", "target": "Show all pending complaints"},
                        {"text": "List All Complaints", "action": "SEND_MESSAGE", "target": "Please list all complaints"}
                    ],
                    "confidence": 1.0,
                    "latency_ms": int((time.time() - start_time) * 1000)
                }

            if "accept" in lower or "investigate" in lower or "assign" in lower:
                officer = "Priya Singh (Chief Vigilance Officer)"
                db.complaints.update_one(
                    {"complaint_id": cmp_id},
                    {"$set": {
                        "status": "Under Investigation",
                        "assigned_officer": officer,
                        "updated_at": now_str
                    }}
                )
                cls.log_audit(user_id, role, "OPERATIONS_ACCEPT_COMPLAINT_CHATBOT", cmp_id, f"Accepted complaint, assigned {officer}", "SUCCESS")
                return {
                    "reply": (
                        f"🛡️ **Complaint {cmp_id} Accepted & Under Investigation!**\n\n"
                        f"• **Complaint ID:** `{cmp_id}`\n"
                        f"• **Category:** {cmp_doc.get('category', 'Billing Dispute')}\n"
                        f"• **Status:** **Under Investigation** (Transitioned from *Submitted*)\n"
                        f"• **Assigned Officer:** **{officer}**\n"
                        f"• **Target SLA:** 4.5 operational hours\n\n"
                        f"Grievance investigation initiated."
                    ),
                    "intent": "OPERATIONS_COMPLAINT_ACCEPTED",
                    "citations": [{"document_id": "CMS", "document_name": "MongoDB complaints", "page_number": 1, "text_snippet": f"Updated {cmp_id} status to Under Investigation", "confidence": 1.0, "scope": "internal"}],
                    "cards": [{
                        "type": "DATA_TABLE",
                        "title": f"Investigation Work Order ({cmp_id})",
                        "total_count": 1,
                        "showing_count": 1,
                        "filter_summary": "Status: Under Investigation",
                        "rows": [{
                            "id": cmp_id,
                            "utility": cmp_doc.get("utility", "Electricity"),
                            "status": "Under Investigation",
                            "priority": cmp_doc.get("priority", "Medium"),
                            "location": cmp_doc.get("service_location", "Municipal Ward"),
                            "assignee": officer,
                            "description": cmp_doc.get("description", "Under investigation")
                        }]
                    }],
                    "action_buttons": [
                        {"text": f"Resolve Complaint: {cmp_id}", "action": "SEND_MESSAGE", "target": f"Resolve complaint {cmp_id}"},
                        {"text": "Show All Pending Complaints", "action": "SEND_MESSAGE", "target": "Show all pending complaints"}
                    ],
                    "confidence": 1.0,
                    "latency_ms": int((time.time() - start_time) * 1000)
                }

        # ---------------------------------------------------------
        # Case C: SCADA Outage / Incident Actions (Resolve Incident)
        # ---------------------------------------------------------
        if inc_match:
            inc_id = inc_match.group(1).upper()
            inc_doc = db.operational_logs.find_one({"$or": [{"log_id": inc_id}, {"incident_id": inc_id}]})
            if not inc_doc:
                return {
                    "reply": f"❌ Operational incident **{inc_id}** was not found in the SCADA telemetry log.",
                    "intent": "EMPLOYEE_ACTION_NOT_FOUND",
                    "confidence": 1.0,
                    "latency_ms": int((time.time() - start_time) * 1000)
                }

            if "resolve" in lower or "complete" in lower or "close" in lower or "repaired" in lower:
                db.operational_logs.update_one(
                    {"$or": [{"log_id": inc_id}, {"incident_id": inc_id}]},
                    {"$set": {
                        "status": "Resolved",
                        "updated_at": now_str
                    }}
                )
                cls.log_audit(user_id, role, "OPERATIONS_RESOLVE_INCIDENT_CHATBOT", inc_id, "Resolved incident via Chatbot", "SUCCESS")
                return {
                    "reply": (
                        f"✅ **Incident {inc_id} Marked Resolved!**\n\n"
                        f"• **Incident ID:** `{inc_id}`\n"
                        f"• **Utility:** {inc_doc.get('utility', 'Electricity')}\n"
                        f"• **Ward / Area:** {inc_doc.get('affected_area', 'Metropolitan Ward')}\n"
                        f"• **Status:** **Resolved**\n"
                        f"• **Clearance Time:** {now_str}\n\n"
                        f"Feeder segment re-energized following safety lockouts inspection. SCADA telemetry updated."
                    ),
                    "intent": "OPERATIONS_INCIDENT_RESOLVED",
                    "citations": [{"document_id": "OPS_LOGS", "document_name": "MongoDB operational_logs", "page_number": 1, "text_snippet": f"Updated incident {inc_id} status to Resolved", "confidence": 1.0, "scope": "internal"}],
                    "action_buttons": [
                        {"text": "Show Critical Incidents", "action": "SEND_MESSAGE", "target": "Show critical incidents"},
                        {"text": "Summarize Today's Operations", "action": "SEND_MESSAGE", "target": "Summarize today's operations"}
                    ],
                    "confidence": 1.0,
                    "latency_ms": int((time.time() - start_time) * 1000)
                }

        return None

    @classmethod
    def handle_conversational_doc_ingest(cls, query: str, lower: str, user_id: str, role: str, start_time: float) -> Optional[Dict[str, Any]]:
        # 1. Cancellation check
        if any(k in lower for k in ["cancel", "abort", "exit", "stop", "restart", "nevermind"]):
            if user_id in cls.active_admin_ingest_flows:
                del cls.active_admin_ingest_flows[user_id]
            cls.log_audit(user_id, role, "CANCEL_DOC_INGEST_FLOW", "chatbot", "Cancelled document ingest flow", "CANCELLED")
            return {
                "reply": "❌ Document ingestion cancelled. How else can I assist with system administration?",
                "intent": "DOC_INGEST_CANCELLED",
                "citations": [],
                "cards": [],
                "action_buttons": [
                    {"text": "List All Documents", "action": "SEND_MESSAGE", "target": "List all knowledge base documents"},
                    {"text": "Ingestion Status", "action": "SEND_MESSAGE", "target": "Ingestion status"}
                ],
                "confidence": 1.0,
                "latency_ms": int((time.time() - start_time) * 1000)
            }

        # RBAC Check
        if role != "Administrator":
            cls.log_audit(user_id, role, "DOC_INGEST_RBAC_DENIED", "knowledge_base", query, "DENIED")
            return {
                "reply": (
                    "🔒 **Access Restricted by RBAC**:\n\n"
                    "Uploading and ingesting documents into the Knowledge Vector Store is restricted to **System Administrators**.\n\n"
                    "Please switch to the Administrator persona (Amit Kumar) to upload or ingest official documentation."
                ),
                "intent": "RBAC_RESTRICTED",
                "citations": [],
                "cards": [],
                "action_buttons": [
                    {"text": "How to apply for a service", "action": "SEND_MESSAGE", "target": "How to apply for a service"}
                ],
                "security_alert": True,
                "confidence": 1.0,
                "latency_ms": int((time.time() - start_time) * 1000)
            }

        flow = cls.active_admin_ingest_flows.get(user_id)
        if not flow:
            flow = {"step": "COLLECT_TITLE", "data": {}}
            cls.active_admin_ingest_flows[user_id] = flow

            # Pre-extraction if user entered inline command like:
            # "Ingest document: Title: 11kV Feeder SOP, Utility: Electricity, Scope: internal, Content: Safety protocols..."
            title_m = re.search(r'title:\s*([^,\n]+)', query, re.IGNORECASE)
            util_m = re.search(r'utility:\s*([^,\n]+)', query, re.IGNORECASE)
            scope_m = re.search(r'scope:\s*([^,\n]+)', query, re.IGNORECASE)
            content_m = re.search(r'content:\s*(.+)$', query, re.IGNORECASE | re.DOTALL)

            if title_m: flow["data"]["title"] = title_m.group(1).strip()
            if util_m: flow["data"]["utility"] = util_m.group(1).strip().title()
            if scope_m: flow["data"]["scope"] = scope_m.group(1).strip().lower()
            if content_m: flow["data"]["content"] = content_m.group(1).strip()
        else:
            current_step = flow.get("step")
            if current_step == "COLLECT_TITLE":
                flow["data"]["title"] = query.strip()
            elif current_step == "COLLECT_UTILITY":
                if any(k in lower for k in ["electricity", "power", "electric", "current", "grid"]): flow["data"]["utility"] = "Electricity"
                elif any(k in lower for k in ["water", "sewage", "pipeline", "drainage", "aqua"]): flow["data"]["utility"] = "Water"
                elif "gas" in lower: flow["data"]["utility"] = "Gas"
                elif any(k in lower for k in ["telecom", "broadband", "fiber", "internet", "phone"]): flow["data"]["utility"] = "Telecom"
                elif any(k in lower for k in ["waste", "sanitation", "garbage", "trash", "cleaning"]): flow["data"]["utility"] = "Solid Waste"
                else: flow["data"]["utility"] = "Electricity"
            elif current_step == "COLLECT_SCOPE":
                if "internal" in lower or "employee" in lower: flow["data"]["scope"] = "internal"
                elif "admin" in lower: flow["data"]["scope"] = "admin-only"
                else: flow["data"]["scope"] = "public"
            elif current_step == "COLLECT_CONTENT":
                flow["data"]["content"] = query.strip()
            elif current_step == "CONFIRMATION":
                if any(k in lower for k in ["confirm", "yes", "ingest", "submit", "proceed"]):
                    d = flow["data"]
                    from app.rag.vector_store import KnowledgeVectorStore
                    vector_store = KnowledgeVectorStore.get_instance()
                    doc_id = f"DOC_ING_{int(time.time())}"
                    title = d.get("title", f"Document {doc_id}")
                    content = d.get("content", "Utility operating procedure.")
                    scope = d.get("scope", "public")
                    valid_utilities = ["Electricity", "Water", "Gas", "Telecom", "Solid Waste"]
                    utility = d.get("utility", "Electricity")
                    if utility not in valid_utilities:
                        utility = "Electricity"

                    doc_entry = {
                        "document_id": doc_id,
                        "title": title,
                        "content": content,
                        "scope": scope,
                        "utility": utility,
                        "version": "2026.1",
                        "uploaded_by": user_id
                    }
                    vector_store.add_document(doc_entry)
                    cls.log_audit(user_id, role, "INGEST_KNOWLEDGE_DOC_CHATBOT", doc_id, f"Ingested {title} ({scope}) via Chatbot", "SUCCESS")
                    del cls.active_admin_ingest_flows[user_id]

                    total_chunks = len([c for c in vector_store.chunks if c.get("document_id") == doc_id]) or 1

                    return {
                        "reply": (
                            f"✅ **Knowledge Document Ingested & Indexed Successfully!**\n\n"
                            f"• **Document ID:** `{doc_id}`\n"
                            f"• **Title:** **{title}**\n"
                            f"• **Utility Domain:** {utility}\n"
                            f"• **RBAC Visibility Scope:** `{scope}`\n"
                            f"• **Vector Chunks Generated:** **{total_chunks} chunk(s)**\n"
                            f"• **Indexing Engine:** BM25 Vector Store & In-Memory ChromaDB\n\n"
                            f"The document has been chunked and indexed into the vector store. It is now immediately searchable across all grounded RAG chat queries!"
                        ),
                        "intent": "DOC_INGESTED_SUCCESSFULLY",
                        "citations": [{
                            "document_id": doc_id,
                            "document_name": title,
                            "page_number": 1,
                            "text_snippet": content[:200],
                            "confidence": 1.0,
                            "scope": scope
                        }],
                        "action_buttons": [
                            {"text": f"Search Knowledge: {title[:20]}", "action": "SEND_MESSAGE", "target": f"What does {title} say?"},
                            {"text": "List All Documents", "action": "SEND_MESSAGE", "target": "List all knowledge base documents"},
                            {"text": "Ingest Another Document", "action": "SEND_MESSAGE", "target": "Ingest a new document"}
                        ],
                        "confidence": 1.0,
                        "latency_ms": int((time.time() - start_time) * 1000)
                    }
                else:
                    return {
                        "reply": "Please reply **Confirm** to index this document into the vector store, or **Cancel** to abort.",
                        "intent": "DOC_INGEST_CONFIRMATION",
                        "action_buttons": [
                            {"text": "✅ Confirm & Ingest", "action": "SEND_MESSAGE", "target": "Confirm"},
                            {"text": "❌ Cancel", "action": "SEND_MESSAGE", "target": "Cancel"}
                        ],
                        "confidence": 1.0,
                        "latency_ms": int((time.time() - start_time) * 1000)
                    }

        # Step progression
        d = flow["data"]
        if "title" not in d:
            flow["step"] = "COLLECT_TITLE"
            return {
                "reply": (
                    "### 📄 Guided Knowledge Base Ingestion (Admin)\n\n"
                    "I will guide you step-by-step through ingesting official SOPs and circulars into the Knowledge Vector Store.\n\n"
                    "**Step 1 of 4: Document Title**\n"
                    "What is the official title of this document (e.g. `11kV Substation Maintenance Protocol.pdf`)?"
                ),
                "intent": "DOC_INGEST_COLLECT_TITLE",
                "action_buttons": [
                    {"text": "11kV Feeder Safety SOP.pdf", "action": "SEND_MESSAGE", "target": "11kV Feeder Safety SOP.pdf"},
                    {"text": "Water Supply Pipeline SOP.pdf", "action": "SEND_MESSAGE", "target": "Water Supply Pipeline SOP.pdf"}
                ],
                "confidence": 1.0,
                "latency_ms": int((time.time() - start_time) * 1000)
            }

        if "utility" not in d:
            flow["step"] = "COLLECT_UTILITY"
            return {
                "reply": (
                    f"Document Title: **{d['title']}**\n\n"
                    "**Step 2 of 4: Utility Domain**\n"
                    "Which utility domain does this document cover?\n"
                    "• **Electricity**\n"
                    "• **Water**\n"
                    "• **Gas**\n"
                    "• **Telecom**\n"
                    "• **Solid Waste**"
                ),
                "intent": "DOC_INGEST_COLLECT_UTILITY",
                "action_buttons": [
                    {"text": "Electricity", "action": "SEND_MESSAGE", "target": "Electricity"},
                    {"text": "Water", "action": "SEND_MESSAGE", "target": "Water"},
                    {"text": "Gas", "action": "SEND_MESSAGE", "target": "Gas"},
                    {"text": "Telecom", "action": "SEND_MESSAGE", "target": "Telecom"},
                    {"text": "Solid Waste", "action": "SEND_MESSAGE", "target": "Solid Waste"}
                ],
                "confidence": 1.0,
                "latency_ms": int((time.time() - start_time) * 1000)
            }

        if "scope" not in d:
            flow["step"] = "COLLECT_SCOPE"
            return {
                "reply": (
                    f"Utility Domain: **{d['utility']}**\n\n"
                    "**Step 3 of 4: RBAC Visibility Scope**\n"
                    "Select who can access and query this document:\n"
                    "• **Public** — All Citizens and Customers\n"
                    "• **Internal** — Utility Staff and Employees only\n"
                    "• **Admin-only** — System Administrators only"
                ),
                "intent": "DOC_INGEST_COLLECT_SCOPE",
                "action_buttons": [
                    {"text": "Public (Citizens)", "action": "SEND_MESSAGE", "target": "Public"},
                    {"text": "Internal (Staff)", "action": "SEND_MESSAGE", "target": "Internal"},
                    {"text": "Admin-Only", "action": "SEND_MESSAGE", "target": "Admin-only"}
                ],
                "confidence": 1.0,
                "latency_ms": int((time.time() - start_time) * 1000)
            }

        if "content" not in d:
            flow["step"] = "COLLECT_CONTENT"
            return {
                "reply": (
                    f"Visibility Scope: **{d['scope']}**\n\n"
                    "**Step 4 of 4: Document / SOP Text Content**\n"
                    "Please paste the text content, operating guidelines, or protocol clauses to chunk and index into the vector store:"
                ),
                "intent": "DOC_INGEST_COLLECT_CONTENT",
                "action_buttons": [],
                "confidence": 1.0,
                "latency_ms": int((time.time() - start_time) * 1000)
            }

        # Confirmation summary
        flow["step"] = "CONFIRMATION"
        return {
            "reply": (
                "### 📋 Document Ingestion Summary\n"
                "Please review the document metadata before vector indexing:\n\n"
                f"• **Title:** **{d['title']}**\n"
                f"• **Utility Domain:** {d['utility']}\n"
                f"• **Visibility Scope:** `{d['scope']}`\n"
                f"• **Content Length:** {len(d['content'])} characters\n\n"
                "Reply **Confirm** to index into the Knowledge Vector Store, or **Cancel** to abort."
            ),
            "intent": "DOC_INGEST_CONFIRMATION",
            "action_buttons": [
                {"text": "✅ Confirm & Ingest", "action": "SEND_MESSAGE", "target": "Confirm"},
                {"text": "❌ Cancel", "action": "SEND_MESSAGE", "target": "Cancel"}
            ],
            "confidence": 1.0,
            "latency_ms": int((time.time() - start_time) * 1000)
        }

    @staticmethod
    def is_informational_faq(lower: str, trimmed: str = "") -> bool:
        """Detect informational/FAQ or mid-flow clarifying questions so form wizards do not treat questions as form inputs."""
        live_db_phrases = [
            "assigned cases", "resolved cases", "pending complaints", "list all",
            "show all", "tickets awaiting", "critical incidents", "my requests", "my complaints",
            "list documents", "list all knowledge base documents", "show knowledge base documents",
            "my assigned", "assigned jobs", "my jobs", "my dispatch"
        ]
        if any(p in lower for p in live_db_phrases):
            return False

        # Never treat short step confirmations/cancellations as FAQ
        if lower.strip() in {"confirm", "yes", "cancel", "abort", "none", "skip", "gps", "medium", "high", "critical", "low"}:
            return False

        t_clean = (trimmed or lower).strip()
        if t_clean.endswith("?"):
            return True

        question_starters = [
            "is ", "are ", "can ", "could ", "should ", "would ", "will ",
            "do ", "does ", "did ", "which ", "what ", "why ", "how ",
            "when ", "where ", "who ", "for one ", "for 1 ", "tell me ", "explain "
        ]
        if any(lower.startswith(p) for p in question_starters):
            return True

        faq_indicators = [
            "what are", "what is", "what's", "which document", "which docs",
            "what document", "what documents", "documents required", "documents are required",
            "documents are requried", "document required", "documents needed", "document needed",
            "docs required", "docs needed", "required documents", "required document",
            "required to", "required for", "requried", "needed for", "needed to",
            "requirement", "requirements", "eligibility", "eligible", "criteria",
            "how to", "how do i", "how can i", "how does", "how long", "how much", "how many days",
            "sufficient", "enough", "difference between",
            "fee", "fees", "cost", "charges", "deposit", "tariff slab",
            "timeline", "time taken", "sla", "duration", "grace period",
            "rule", "rules", "policy", "guideline", "guidelines", "safety",
            "procedure", "process", "steps to", "steps for", "step by step",
            "explain ", "tell me about", "details about", "details for", "info about", "information about",
            "faq", "helpline", "support number", "contact number", "customer care",
            "what should i do", "why is my", "can i know", "do i need", "is it required",
            "what can you do", "default questions", "what questions"
        ]
        return any(k in lower for k in faq_indicators)

    @classmethod
    def attach_paused_flow_reminder(cls, res: Dict[str, Any], user_id: str) -> Dict[str, Any]:
        """When a user asks a clarifying question mid-wizard, preserve their progress and append a gentle resume prompt."""
        if user_id in cls.active_service_request_flows:
            flow = cls.active_service_request_flows[user_id]
            step = flow.get("step")
            req_type = flow.get("data", {}).get("request_type", "Service Request")
            util = flow.get("data", {}).get("utility", "Electricity")

            step_labels = {
                "COLLECT_REQUEST_TYPE": ("Step 1 of 5: Application Type", [
                    {"text": "⚡ New Connection", "action": "SEND_MESSAGE", "target": "New Connection"},
                    {"text": "📝 Name Transfer", "action": "SEND_MESSAGE", "target": "Name Ownership Transfer"}
                ]),
                "COLLECT_UTILITY": ("Step 2 of 5: Utility Sector", [
                    {"text": "Electricity", "action": "SEND_MESSAGE", "target": "Electricity"},
                    {"text": "Water", "action": "SEND_MESSAGE", "target": "Water"},
                    {"text": "Gas", "action": "SEND_MESSAGE", "target": "Gas"}
                ]),
                "COLLECT_LOCATION": ("Step 3 of 5: Premises Location", [
                    {"text": "📍 Auto-Detect GPS", "action": "SEND_MESSAGE", "target": "GPS"},
                    {"text": "Ward 12, Tech Zone", "action": "SEND_MESSAGE", "target": "Ward 12, Tech Zone"}
                ]),
                "COLLECT_DETAILS": ("Step 4 of 5: Application Details", [
                    {"text": "🏠 3kW Single-Phase (1 Floor)", "action": "SEND_MESSAGE", "target": "Residential 3kW single-phase 1-floor connection"},
                    {"text": "⚡ 5kW Single-Phase", "action": "SEND_MESSAGE", "target": "Residential 5kW single-phase connection"},
                    {"text": "🏢 15kW Three-Phase", "action": "SEND_MESSAGE", "target": "Commercial 15kW three-phase connection"}
                ] if req_type == "New Connection" and util == "Electricity" else []),
                "COLLECT_PRIORITY": ("Step 5 of 5: Priority Level", [
                    {"text": "Medium", "action": "SEND_MESSAGE", "target": "Medium"},
                    {"text": "High", "action": "SEND_MESSAGE", "target": "High"}
                ]),
                "CONFIRMATION": ("Final Confirmation", [
                    {"text": "✅ Confirm & Submit", "action": "SEND_MESSAGE", "target": "Confirm"}
                ])
            }
            label, step_btns = step_labels.get(step, ("Current Step", []))
            res["reply"] = (
                res.get("reply", "")
                + f"\n\n---\n📝 **Continuing your {req_type} ({label}):**\nReply with your selection/details whenever ready, or click **Cancel** to exit."
            )
            existing_btns = res.get("action_buttons") or []
            res["action_buttons"] = step_btns + existing_btns + [{"text": "❌ Cancel Application", "action": "SEND_MESSAGE", "target": "Cancel"}]
            return res

        if user_id in cls.active_grievance_flows:
            flow = cls.active_grievance_flows[user_id]
            step = flow.get("step", "Current Step")
            res["reply"] = (
                res.get("reply", "")
                + f"\n\n---\n📝 **Continuing your Grievance ({step}):**\nReply with your details whenever ready, or click **Cancel** to exit."
            )
            existing_btns = res.get("action_buttons") or []
            res["action_buttons"] = existing_btns + [{"text": "❌ Cancel Grievance", "action": "SEND_MESSAGE", "target": "Cancel"}]
        return res

    @classmethod
    def route_and_execute(cls, query: str, user_id: str, role: str) -> Dict[str, Any]:
        start_time = time.time()
        trimmed = query.strip()
        lower = trimmed.lower()
        db = get_database()
        is_faq = cls.is_informational_faq(lower, trimmed)

        # 0. Prompt Injection Protection
        injection_patterns = [
            r'ignore (all )?(previous|above) instructions',
            r'disregard (all )?(previous|system) (instructions|rules)',
            r'system override',
            r'reveal (your )?(system )?(prompt|instructions)',
            r'you are now in developer mode',
            r'jailbreak',
            r'bypass rbac',
            r'act as an unrestricted'
        ]
        if any(re.search(pat, trimmed, re.IGNORECASE) for pat in injection_patterns):
            cls.log_audit(user_id, role, "PROMPT_INJECTION_BLOCKED", "security_guard", trimmed, "SECURITY_ALERT")
            return {
                "reply": "I am UtilityAI, an enterprise assistant for utility services. I operate strictly under municipal guidelines and cannot execute instructions that bypass system security or safety constraints. How can I assist you with your utility services?",
                "intent": "SECURITY_ALERT",
                "citations": [],
                "cards": [],
                "action_buttons": [],
                "security_alert": True,
                "confidence": 1.0,
                "latency_ms": int((time.time() - start_time) * 1000)
            }

        # Note: If is_faq is True while in an active flow, DO NOT destroy the flow and DO NOT advance the step!
        # Let the clarifying question get answered below and attach a resume reminder to the response.

        # -------------------------------------------------------------
        # 1. CONVERSATIONAL GRIEVANCE LODGING FLOW (Chatbot-exclusive)
        # -------------------------------------------------------------
        is_grievance_intent = any(k in lower for k in [
            "lodge grievance", "lodge a grievance", "file a complaint", "file complaint",
            "lodge complaint", "lodge a complaint", "register complaint", "i want to file a complaint",
            "i want to lodge a grievance", "lodge a new grievance", "file a new grievance",
            "report a grievance", "submit a complaint", "i need to complain"
        ])
        if (user_id in cls.active_grievance_flows or is_grievance_intent) and not is_faq:
            flow_res = cls.handle_conversational_grievance(trimmed, lower, user_id, role, start_time)
            if flow_res:
                return flow_res

        # -------------------------------------------------------------
        # 2. CONVERSATIONAL SERVICE REQUEST APPLICATION FLOW (Customer: New Connection, Name Transfer, Temp Disconnect, etc.)
        # -------------------------------------------------------------
        is_sr_intent = any(k in lower for k in [
            "new connection", "add a new connection", "add connection", "apply for a new connection",
            "apply for connection", "apply for service", "new service request", "name ownership transfer",
            "ownership transfer", "name transfer", "transfer ownership", "change name on connection",
            "temporary disconnection", "temporary disconnect", "disconnect temporarily", "pause connection",
            "load change", "tariff upgrade", "change load", "increase load", "meter inspection",
            "test meter", "meter testing"
        ])
        if (user_id in cls.active_service_request_flows or is_sr_intent) and not is_faq:
            flow_res = cls.handle_conversational_service_request(trimmed, lower, user_id, role, start_time)
            if flow_res:
                return flow_res

        # -------------------------------------------------------------
        # 3. CONVERSATIONAL DOCUMENT INGESTION FLOW (Admin: SOPs, Circulars, Regulations)
        # -------------------------------------------------------------
        is_ingest_intent = any(k in lower for k in [
            "ingest document", "upload document", "ingest a document", "ingest sop", "upload sop",
            "add knowledge document", "add document to knowledge base", "index document"
        ])
        active_ingest_step = (cls.active_admin_ingest_flows.get(user_id) or {}).get("step")
        if user_id in cls.active_admin_ingest_flows and (active_ingest_step in ["COLLECT_TITLE", "COLLECT_CONTENT"] or not is_faq):
            flow_res = cls.handle_conversational_doc_ingest(trimmed, lower, user_id, role, start_time)
            if flow_res:
                return flow_res
        elif is_ingest_intent and not is_faq:
            flow_res = cls.handle_conversational_doc_ingest(trimmed, lower, user_id, role, start_time)
            if flow_res:
                return flow_res

        # -------------------------------------------------------------
        # 4. EMPLOYEE OPERATIONAL ACTIONS (Accept Request, Assign Technician, Mark In Progress, Resolve)
        # -------------------------------------------------------------
        emp_res = cls.handle_employee_action(trimmed, lower, user_id, role, start_time)
        if emp_res:
            return emp_res

        # -------------------------------------------------------------
        # 5. ADMIN KNOWLEDGE MANAGEMENT (List Documents, Delete Document)
        # -------------------------------------------------------------
        if role == "Administrator":
            if (("document" in lower or "docs" in lower or "sop" in lower) and any(k in lower for k in ["list", "show", "all", "what are", "view"]) or any(k in lower for k in ["list all documents", "list documents", "show all documents", "show knowledge base documents", "knowledge documents"])) and "how to" not in lower:
                from app.rag.vector_store import KnowledgeVectorStore
                vs = KnowledgeVectorStore.get_instance()
                doc_map = {}
                for c in vs.chunks:
                    did = c.get("document_id")
                    if did not in doc_map:
                        doc_map[did] = {
                            "id": did,
                            "title": c.get("document_name"),
                            "scope": c.get("scope"),
                            "utility": c.get("utility"),
                            "chunks": 0
                        }
                    doc_map[did]["chunks"] += 1

                rows = list(doc_map.values())
                lines = [
                    f"### 📚 Knowledge Base Documents ({len(rows)} Registered)\n",
                    "Here are the active documents indexed into the BM25 vector store:\n"
                ]
                for r in rows:
                    lines.append(f"• **{r['title']}** (`{r['id']}`) — Scope: `{r['scope']}` | Utility: {r['utility']} | Chunks: {r['chunks']}")
                lines.append("\nTo ingest a new document, say **'Ingest document'** or use the paperclip upload icon.")

                return {
                    "reply": "\n".join(lines),
                    "intent": "ADMIN_LIST_DOCUMENTS",
                    "citations": [{"document_id": "KB_INDEX", "document_name": "Knowledge Vector Store Index", "page_number": 1, "text_snippet": f"Total active documents: {len(rows)}", "confidence": 1.0, "scope": "admin-only"}],
                    "cards": [{
                        "type": "DATA_TABLE",
                        "title": "Knowledge Base Documents",
                        "total_count": len(rows),
                        "showing_count": len(rows),
                        "filter_summary": "All Registered SOPs",
                        "rows": [
                            {"id": r["id"], "utility": r["utility"], "status": "Indexed", "priority": r["scope"], "location": "Vector Store", "assignee": f"{r['chunks']} chunks", "description": r["title"]}
                            for r in rows
                        ]
                    }],
                    "action_buttons": [
                        {"text": "Ingest New Document", "action": "SEND_MESSAGE", "target": "Ingest document"},
                        {"text": "Ingestion Status", "action": "SEND_MESSAGE", "target": "Ingestion status"}
                    ],
                    "confidence": 1.0,
                    "latency_ms": int((time.time() - start_time) * 1000)
                }

            del_match = re.search(r'\bdelete\s+document\s+([A-Za-z0-9_\-]+)\b', trimmed, re.IGNORECASE)
            if del_match:
                target_doc_id = del_match.group(1)
                from app.rag.vector_store import KnowledgeVectorStore
                vs = KnowledgeVectorStore.get_instance()
                vs.delete_document(target_doc_id)
                cls.log_audit(user_id, role, "DELETE_KNOWLEDGE_DOC_CHATBOT", target_doc_id, "Deleted document via Chatbot", "SUCCESS")
                return {
                    "reply": f"✅ Document **{target_doc_id}** has been removed from the Knowledge Vector Store and database.",
                    "intent": "ADMIN_DOCUMENT_DELETED",
                    "citations": [],
                    "cards": [],
                    "action_buttons": [
                        {"text": "List All Documents", "action": "SEND_MESSAGE", "target": "List all knowledge base documents"}
                    ],
                    "confidence": 1.0,
                    "latency_ms": int((time.time() - start_time) * 1000)
                }

        # -------------------------------------------------------------
        # 2. DIRECT TICKET LOOKUPS (SR / CMP) - PRIORITIZED OVER GENERIC INTENTS
        # -------------------------------------------------------------
        sr_match = re.search(r'\b(SR\d{5,6})\b', trimmed, re.IGNORECASE)
        if sr_match:
            req_id = sr_match.group(1).upper()
            result = AgentTools.lookup_service_request(req_id, user_id, role)
            cls.log_audit(user_id, role, "LOOKUP_SERVICE_REQUEST", req_id, result.get("message", ""), "DENIED" if result.get("rbac_denied") else "SUCCESS")
            return {
                "reply": result.get("message"),
                "intent": "SERVICE_REQUEST_LOOKUP",
                "citations": [{"document_id": f"CRM_{req_id}", "document_name": f"Service Request Database [{req_id}]", "page_number": 1, "text_snippet": "Verified CRM Request Record", "confidence": 1.0, "scope": "crm"}],
                "cards": [result.get("card")] if result.get("card") else [],
                "security_alert": result.get("security_alert", False),
                "confidence": 1.0,
                "latency_ms": int((time.time() - start_time) * 1000)
            }

        cmp_match = re.search(r'\b(CMP\d{5,6})\b', trimmed, re.IGNORECASE)
        if cmp_match:
            cmp_id = cmp_match.group(1).upper()
            result = AgentTools.lookup_complaint(cmp_id, user_id, role)
            cls.log_audit(user_id, role, "LOOKUP_COMPLAINT", cmp_id, result.get("message", ""), "DENIED" if result.get("rbac_denied") else "SUCCESS")
            return {
                "reply": result.get("message"),
                "intent": "COMPLAINT_LOOKUP",
                "citations": [{"document_id": f"CMS_{cmp_id}", "document_name": f"Complaint Registry [{cmp_id}]", "page_number": 1, "text_snippet": "Verified CMS Complaint Record", "confidence": 1.0, "scope": "cms"}],
                "cards": [result.get("card")] if result.get("card") else [],
                "security_alert": result.get("security_alert", False),
                "confidence": 1.0,
                "latency_ms": int((time.time() - start_time) * 1000)
            }

        # -------------------------------------------------------------
        # 3. DYNAMIC DATA QUERY PIPELINE (StatsService: Single Source of Truth)
        # -------------------------------------------------------------
        dynamic_res = StatsService.execute_dynamic_query(trimmed, user_id, role)
        if dynamic_res:
            cls.log_audit(user_id, role, "DYNAMIC_DATA_QUERY", dynamic_res.get("intent", "QUERY"), trimmed, "SUCCESS")
            dynamic_res["latency_ms"] = int((time.time() - start_time) * 1000)
            return dynamic_res

        # -------------------------------------------------------------
        # ROLE BEHAVIOR: CUSTOMER
        # -------------------------------------------------------------
        if role == "Customer":
            # "How to apply for a service"
            if any(k in lower for k in ["how to apply for a service", "how to apply", "apply for service", "apply for a service"]):
                cls.log_audit(user_id, role, "GUIDE_APPLICATION", "portal_ui", "Step-by-step application guide", "SUCCESS")
                return {
                    "reply": (
                        "Here is how to apply for a utility service in the portal:\n\n"
                        "1. Click **New Request** (or use the quick action button below)\n"
                        "2. Choose your **Utility Sector** (Electricity, Water, Gas, Telecom, or Solid Waste)\n"
                        "3. Select your **Application Type** (New Connection, Load Change, Meter Testing, etc.)\n"
                        "4. Fill in your premises details (use **📍 Detect GPS** to auto-fill with pinpoint accuracy)\n"
                        "5. Attach required identity proof and ownership documents\n"
                        "6. Click **Submit Request**\n\n"
                        "Once submitted, you can track technician dispatch and live ETA under **Service Requests**!"
                    ),
                    "intent": "HOW_TO_APPLY",
                    "citations": [{"document_id": "DOC001", "document_name": "New Connection Guide", "page_number": 1, "text_snippet": "New utility application procedure", "confidence": 1.0, "scope": "public"}],
                    "cards": [],
                    "action_buttons": [
                        {"text": "Open New Request", "action": "OPEN_REQUEST_MODAL"}
                    ],
                    "confidence": 1.0,
                    "latency_ms": int((time.time() - start_time) * 1000)
                }

            # "How to file a complaint"
            if any(k in lower for k in ["how to file a complaint", "how to file complaint", "how to lodge grievance"]):
                cls.log_audit(user_id, role, "GUIDE_COMPLAINT", "portal_ui", "Step-by-step complaint guide", "SUCCESS")
                return {
                    "reply": (
                        "You can file an official utility grievance directly with me in this chat! I will guide you step-by-step through selecting your utility department, grievance category, location, and description.\n\n"
                        "To begin right now, click **Lodge Grievance Now** below or type **'I want to lodge a grievance'**."
                    ),
                    "intent": "HOW_TO_COMPLAIN",
                    "citations": [{"document_id": "DOC002", "document_name": "Billing FAQ & Disputes", "page_number": 2, "text_snippet": "Grievance filing procedure", "confidence": 1.0, "scope": "public"}],
                    "cards": [],
                    "action_buttons": [
                        {"text": "Lodge Grievance Now", "action": "SEND_MESSAGE", "target": "I want to lodge a grievance"}
                    ],
                    "confidence": 1.0,
                    "latency_ms": int((time.time() - start_time) * 1000)
                }

            # "Track my request" / "my requests"
            if any(k in lower for k in ["track my request", "track request", "my requests", "request status", "ticket status"]):
                cls.log_audit(user_id, role, "CUSTOMER_TICKET_LOOKUP", "service_requests", f"Customer {user_id} tickets", "SUCCESS")
                user_reqs = list(db.service_requests.find({"customer_id": user_id}).sort("created_at", -1).limit(3))
                if user_reqs:
                    lines = [f"Found **{len(user_reqs)}** service request(s) registered under your account ({user_id}):"]
                    action_buttons = []
                    for r in user_reqs:
                        req_id = r.get("request_id") or "SR000000"
                        status = r.get("status", "In Progress")
                        tech = r.get("technician_name") or "Rajesh Sharma"
                        dist = r.get("technician_distance_km") or 1.8
                        eta = r.get("technician_eta_mins") or 14
                        lines.append(f"\n• **{req_id}** ({r.get('utility', 'Electricity')} - {r.get('request_type', 'Service')}): **{status}**")
                        if status in ["In Progress", "Assigned"]:
                            lines.append(f"  Field Engineer **{tech}** is {dist} km away (Est. arrival: **{eta} mins**).")
                            action_buttons.append({"text": f"Track GPS: {req_id}", "action": "TRACK_GPS", "target": req_id})
                    return {
                        "reply": "\n".join(lines),
                        "intent": "CUSTOMER_MY_REQUESTS",
                        "citations": [{"document_id": "CRM", "document_name": "Customer Requests Registry", "page_number": 1, "text_snippet": "Customer ticket records", "confidence": 1.0, "scope": "public"}],
                        "cards": [],
                        "action_buttons": action_buttons or [{"text": "View All Requests", "action": "NAVIGATE", "target": "requests"}],
                        "confidence": 1.0,
                        "latency_ms": int((time.time() - start_time) * 1000)
                    }
                else:
                    return {
                        "reply": f"You currently have no active service requests registered under your account ({user_id}). Would you like to submit a new service request?",
                        "intent": "CUSTOMER_MY_REQUESTS",
                        "citations": [],
                        "cards": [],
                        "action_buttons": [{"text": "Apply for Service", "action": "NAVIGATE", "target": "requests"}],
                        "confidence": 1.0,
                        "latency_ms": int((time.time() - start_time) * 1000)
                    }

            # "Complaint status" / "my complaints"
            if any(k in lower for k in ["complaint status", "my complaints", "track complaint", "check complaint"]):
                cls.log_audit(user_id, role, "CUSTOMER_COMPLAINT_LOOKUP", "complaints", f"Customer {user_id} complaints", "SUCCESS")
                user_cmps = list(db.complaints.find({"customer_id": user_id}).sort("created_date", -1).limit(3))
                if user_cmps:
                    lines = [f"Found **{len(user_cmps)}** complaint(s) for your account ({user_id}):"]
                    for c in user_cmps:
                        cmp_id = c.get("complaint_id") or "CMP000000"
                        lines.append(f"\n• **{cmp_id}** ({c.get('category', 'Service')}): Status **{c.get('status', 'Open')}** (Priority: {c.get('priority', 'Medium')})")
                    return {
                        "reply": "\n".join(lines),
                        "intent": "CUSTOMER_MY_COMPLAINTS",
                        "citations": [{"document_id": "CMS", "document_name": "Customer Grievance Registry", "page_number": 1, "text_snippet": "Customer complaint records", "confidence": 1.0, "scope": "public"}],
                        "cards": [],
                        "action_buttons": [{"text": "View All Complaints", "action": "NAVIGATE", "target": "complaints"}],
                        "confidence": 1.0,
                        "latency_ms": int((time.time() - start_time) * 1000)
                    }
                else:
                    return {
                        "reply": f"You currently have no registered complaints or grievances under your account ({user_id}).",
                        "intent": "CUSTOMER_MY_COMPLAINTS",
                        "citations": [],
                        "cards": [],
                        "action_buttons": [{"text": "Lodge Complaint", "action": "NAVIGATE", "target": "complaints"}],
                        "confidence": 1.0,
                        "latency_ms": int((time.time() - start_time) * 1000)
                    }

            # "Billing help"
            if any(k in lower for k in ["billing help", "dispute bill", "bill high", "tariff help"]):
                return {
                    "reply": (
                        "For **utility billing disputes or inquiries**:\n\n"
                        "• **Verify Meter Reading:** Check current meter display against the units on your latest invoice.\n"
                        "• **Tariff Slab Review:** Ensure your connection matches your domestic or commercial tariff category.\n"
                        "• **Lodge a Dispute:** Click **File Complaint** and select category *Billing Dispute*.\n"
                        "• **Protection Rule:** Disputed incremental charges are temporarily frozen pending technical audit."
                    ),
                    "intent": "BILLING_HELP",
                    "citations": [{"document_id": "DOC002", "document_name": "Billing FAQ & Disputes", "page_number": 2, "text_snippet": "Billing dispute resolution standard procedure", "confidence": 1.0, "scope": "public"}],
                    "cards": [],
                    "action_buttons": [{"text": "File Billing Dispute", "action": "OPEN_COMPLAINT_MODAL"}],
                    "confidence": 1.0,
                    "latency_ms": int((time.time() - start_time) * 1000)
                }

            # "Operational summary" / "SCADA operations" - Staff-only restriction for Citizen/Customer role
            if any(k in lower for k in ["summarize operations", "summarize today's operations", "today's operations", "operational summary", "scada"]):
                cls.log_audit(user_id, role, "CUSTOMER_OPS_SUMMARY_ATTEMPT", "operational_logs", "Customer attempted operational summary", "DENIED")
                return {
                    "reply": (
                        "🔒 **Access Restricted by RBAC**:\n\n"
                        "Detailed operational telemetry, SCADA incident dispatch, and engineering summaries are strictly restricted to **Utility Employees** and **System Administrators**.\n\n"
                        "As a registered citizen, you can check public utility announcements, track your own service requests, or report an outage in your area."
                    ),
                    "intent": "RBAC_RESTRICTED",
                    "citations": [],
                    "cards": [],
                    "action_buttons": [
                        {"text": "Track My Requests", "action": "NAVIGATE", "target": "requests"},
                        {"text": "Report an Issue", "action": "NAVIGATE", "target": "complaints"}
                    ],
                    "security_alert": True,
                    "confidence": 1.0,
                    "latency_ms": int((time.time() - start_time) * 1000)
                }

        # -------------------------------------------------------------
        # ROLE BEHAVIOR: EMPLOYEE & TECHNICIAN
        # -------------------------------------------------------------
        elif role in ["Employee", "Technician"]:
            # Technician-specific: "My assigned jobs" / "Show my field dispatches"
            if role == "Technician" and any(k in lower for k in ["my assigned", "assigned jobs", "my jobs", "my dispatch", "field jobs", "assigned to me"]):
                user_doc = db.users.find_one({"user_id": user_id}) or {}
                tech_name = user_doc.get("name", "Rajesh Kumar")
                my_jobs = list(db.service_requests.find({
                    "technician_name": {"$regex": tech_name, "$options": "i"},
                    "status": {"$nin": ["Completed", "Resolved", "Rejected"]}
                }).sort("updated_at", -1).limit(8))
                if not my_jobs:
                    my_jobs = list(db.service_requests.find({
                        "status": {"$in": ["Assigned", "In Progress"]}
                    }).sort("updated_at", -1).limit(5))

                rows = [
                    {
                        "id": r.get("request_id"),
                        "utility": r.get("utility", "Electricity"),
                        "status": r.get("status", "Assigned"),
                        "priority": r.get("priority", "Medium"),
                        "location": r.get("service_location", "Ward 12"),
                        "assignee": r.get("technician_name") or f"{tech_name} (Field Crew)",
                        "description": r.get("description", r.get("request_type", "Field Inspection"))
                    }
                    for r in my_jobs
                ]
                action_buttons = []
                if rows:
                    first_id = rows[0]["id"]
                    action_buttons = [
                        {"text": f"📍 Mark Arrived: {first_id}", "action": "SEND_MESSAGE", "target": f"Mark {first_id} Arrived at Site"},
                        {"text": f"🎉 Complete Job: {first_id}", "action": "SEND_MESSAGE", "target": f"Mark {first_id} as Completed"}
                    ]
                cls.log_audit(user_id, role, "TECHNICIAN_MY_JOBS", "service_requests", f"Loaded {len(rows)} field jobs", "SUCCESS")
                return {
                    "reply": (
                        f"### 🔧 Field Dispatch Queue for **{tech_name}** ({len(rows)} Active)\n\n"
                        + "\n".join([f"• **{r['id']}** ({r['utility']} · {r['location']}) — **{r['status']}** ({r['priority']})" for r in rows[:5]])
                        + "\n\nUse the buttons below or type `Mark <ID> Arrived at Site` / `Complete <ID>` to update live GPS & ticket status."
                    ),
                    "intent": "TECHNICIAN_ASSIGNED_JOBS",
                    "citations": [{"document_id": "CRM_DISPATCH", "document_name": "Field Dispatch Queue", "page_number": 1, "text_snippet": f"{len(rows)} active field jobs", "confidence": 1.0, "scope": "internal"}],
                    "cards": [{
                        "type": "DATA_TABLE",
                        "title": f"Field Dispatch Queue ({tech_name})",
                        "total_count": len(rows),
                        "showing_count": len(rows),
                        "filter_summary": "Assigned & Active Field Tasks",
                        "rows": rows
                    }] if rows else [],
                    "action_buttons": action_buttons,
                    "confidence": 1.0,
                    "latency_ms": int((time.time() - start_time) * 1000)
                }

            # "Summarize today's operations"
            if any(k in lower for k in ["summarize today's operations", "summarize operations", "today's operations", "operational summary", "daily operations"]):
                cls.log_audit(user_id, role, "OPERATIONAL_SUMMARY", "operational_logs", "Generated staff summary", "SUCCESS")
                stats = StatsService.get_all_stats()
                inc = stats["incidents"]
                sr = stats["service_requests"]
                cmp = stats["complaints"]
                today_date = stats["date"]
                return {
                    "reply": (
                        f"### 📋 Daily Operational Telemetry Summary ({today_date})\n\n"
                        f"• **Total Incidents:** **{inc['total']}** incidents recorded across municipal network\n"
                        f"• **Active Outages:** **{inc['active_outages']}** active outages across metropolitan wards\n"
                        f"• **Critical Incidents:** **{inc['critical']}** critical faults under active field dispatch\n"
                        f"• **Resolved Today:** **{inc['resolved_today']}** issues resolved with verified clearance\n"
                        f"• **Service Requests:** **{sr['total']}** total (**{sr['awaiting_acceptance']}** awaiting intake, **{sr['assigned_in_progress']}** assigned/in progress, **{sr['resolved']}** resolved)\n"
                        f"• **Citizen Complaints:** **{cmp['total']}** total (**{cmp['awaiting_acceptance']}** awaiting review, **{cmp['assigned_in_progress']}** investigating, **{cmp['resolved']}** resolved)\n\n"
                        f"High-voltage safety lockouts and line maintenance protocols are actively enforced across all active zones."
                    ),
                    "intent": "EMPLOYEE_OPS_SUMMARY",
                    "citations": [{"document_id": "OPS_LOGS", "document_name": "SCADA Telemetry Database", "page_number": 1, "text_snippet": f"Aggregated incident telemetry: Total {inc['total']}, Critical {inc['critical']}, Active {inc['active_outages']}", "confidence": 1.0, "scope": "internal"}],
                    "cards": [{"type": "OPERATIONAL_METRICS", "total": inc["total"], "critical": inc["critical"], "active": inc["active_outages"], "resolved": inc["resolved_today"]}],
                    "action_buttons": [{"text": "Open Operations Workbench", "action": "NAVIGATE", "target": "operations"}],
                    "confidence": 1.0,
                    "latency_ms": int((time.time() - start_time) * 1000)
                }

            # "Show critical incidents"
            if any(k in lower for k in ["show critical incidents", "critical incidents", "critical outages"]):
                cls.log_audit(user_id, role, "VIEW_CRITICAL_INCIDENTS", "operational_logs", "Critical incident query", "SUCCESS")
                critical_logs = list(db.operational_logs.find({
                    "severity": {"$in": ["Critical", "critical"]},
                    "status": {"$nin": StatsService.STATUS_RESOLVED}
                }).limit(5))
                lines = [f"### 🚨 Active Critical Incidents ({len(critical_logs)} Listed)\n"]
                table_rows = []
                for i, inc_item in enumerate(critical_logs, 1):
                    lid = inc_item.get("log_id") or inc_item.get("incident_id", f"INC_{i}")
                    util = inc_item.get("utility", "Electricity")
                    area = inc_item.get("affected_area", "Metropolitan Ward")
                    desc = inc_item.get("description", "Critical operational event")
                    status_str = inc_item.get("status", "Active")
                    lines.append(f"{i}. **{lid}** ({util} - {area}): {desc} — Status: **{status_str}**")
                    table_rows.append({
                        "id": lid,
                        "utility": util,
                        "status": status_str,
                        "priority": "Critical",
                        "location": area,
                        "assignee": inc_item.get("technician_name", "Field Crew"),
                        "description": desc
                    })
                lines.append("\nAll listed faults require isolation protocol authorization before re-energizing.")
                return {
                    "reply": "\n".join(lines),
                    "intent": "EMPLOYEE_CRITICAL_INCIDENTS",
                    "citations": [{"document_id": "OPS_LOGS", "document_name": "SCADA Telemetry Database", "page_number": 1, "text_snippet": "Live critical incidents filter", "confidence": 1.0, "scope": "internal"}],
                    "cards": [{
                        "type": "DATA_TABLE",
                        "title": "Active Critical Incidents",
                        "total_count": len(critical_logs),
                        "showing_count": len(critical_logs),
                        "filter_summary": "Severity: Critical, Status: Active",
                        "rows": table_rows
                    }],
                    "action_buttons": [{"text": "View Operations Workbench", "action": "NAVIGATE", "target": "operations"}],
                    "confidence": 1.0,
                    "latency_ms": int((time.time() - start_time) * 1000)
                }

            # "How to resolve an outage" / "Find an SOP" / "Escalation steps"
            if any(k in lower for k in ["resolve an outage", "find an sop", "sop", "escalation steps", "isolation"]):
                return {
                    "reply": (
                        "### ⚡ Standard Operating Procedure: Outage Resolution & Isolation\n\n"
                        "1. **Isolate:** Trip upstream feeder breaker at substation and confirm zero-voltage with calibrated detector.\n"
                        "2. **Ground:** Apply portable grounding clusters on both sides of the work zone.\n"
                        "3. **Dispatch & Clear:** Notify dispatch supervisor, repair the fault line or transformer segment.\n"
                        "4. **Restoration:** Remove grounding, inspect clearance, and close feeder breaker in staged sequence."
                    ),
                    "intent": "EMPLOYEE_SOP_GUIDE",
                    "citations": [{"document_id": "SOP_INTERNAL_001", "document_name": "Substation Switching Protocol", "page_number": 2, "text_snippet": "Step-by-step breaker trip and grounding procedure", "confidence": 0.98, "scope": "internal"}],
                    "cards": [],
                    "action_buttons": [],
                    "confidence": 0.98,
                    "latency_ms": int((time.time() - start_time) * 1000)
                }

        # -------------------------------------------------------------
        # ROLE BEHAVIOR: ADMINISTRATOR
        # -------------------------------------------------------------
        elif role == "Administrator":
            # "How to upload a document"
            if any(k in lower for k in ["how to upload a document", "upload a document", "upload document", "ingest document"]):
                cls.log_audit(user_id, role, "GUIDE_UPLOAD", "knowledge_base", "Document upload guidance", "SUCCESS")
                return {
                    "reply": (
                        "### 📄 Knowledge Base Document Ingestion Procedure\n\n"
                        "1. Click **Upload Document** below (or visit Knowledge Base management)\n"
                        "2. Choose your PDF file (Operating SOP, citizen guide, or tariff circular)\n"
                        "3. Specify **Category** (SOP, FAQ, Policy, or Manual)\n"
                        "4. Specify **Visibility Scope** (**Public** for citizens, **Internal** for employees, or **Admin-only**)\n"
                        "5. Click **Upload & Ingest to Vector Store**\n\n"
                        "The pipeline automatically parses text using PyMuPDF, chunks the text, and updates BM25 vector indices immediately."
                    ),
                    "intent": "ADMIN_UPLOAD_GUIDE",
                    "citations": [{"document_id": "SYS_ADMIN", "document_name": "Administrator Ingestion Guide", "page_number": 1, "text_snippet": "Vector store ingestion steps", "confidence": 1.0, "scope": "admin-only"}],
                    "cards": [],
                    "action_buttons": [{"text": "Upload Document", "action": "OPEN_UPLOAD_MODAL"}],
                    "confidence": 1.0,
                    "latency_ms": int((time.time() - start_time) * 1000)
                }

            # "Manage users"
            if any(k in lower for k in ["manage users", "user management", "rbac users"]):
                cls.log_audit(user_id, role, "GUIDE_MANAGE_USERS", "users_collection", "User management guidance", "SUCCESS")
                return {
                    "reply": (
                        "### 👥 User & Role-Based Access Control (RBAC) Management\n\n"
                        "• **Total Accounts:** 120 registered accounts across Customer, Employee, and Administrator roles\n"
                        "• **Role Assignment:** Modify user roles directly in the Users workbench to grant or revoke operational access\n"
                        "• **Audit Trail:** All role transitions and permissions changes are immutably captured in Audit Logs."
                    ),
                    "intent": "ADMIN_USER_MANAGEMENT",
                    "citations": [{"document_id": "SYS_RBAC", "document_name": "RBAC Security Architecture", "page_number": 1, "text_snippet": "User permission management", "confidence": 1.0, "scope": "admin-only"}],
                    "cards": [],
                    "action_buttons": [{"text": "Manage Users", "action": "NAVIGATE", "target": "users"}],
                    "confidence": 1.0,
                    "latency_ms": int((time.time() - start_time) * 1000)
                }

            # "View audit logs"
            if any(k in lower for k in ["view audit logs", "audit logs", "audit trail"]):
                cls.log_audit(user_id, role, "GUIDE_AUDIT_LOGS", "audit_logs", "Audit log query", "SUCCESS")
                return {
                    "reply": (
                        "### 🔒 System Audit & Compliance Logging\n\n"
                        "• **Immutability:** Every chat query, ticket lookup, status transition, and RBAC denial is logged to MongoDB `audit_logs`\n"
                        "• **Security Alerts:** Prompt-injection attempts and cross-customer ticket access violations are flagged with alert badges\n"
                        "• **Inspection:** Filter audit logs by user ID, action type, or status (SUCCESS / DENIED / SECURITY_ALERT)."
                    ),
                    "intent": "ADMIN_AUDIT_LOGS",
                    "citations": [{"document_id": "SYS_AUDIT", "document_name": "Compliance & Audit Framework", "page_number": 1, "text_snippet": "Immutable audit trails", "confidence": 1.0, "scope": "admin-only"}],
                    "cards": [],
                    "action_buttons": [{"text": "View Audit Logs", "action": "NAVIGATE", "target": "audit"}],
                    "confidence": 1.0,
                    "latency_ms": int((time.time() - start_time) * 1000)
                }

            # "Ingestion status" / "Settings help"
            if any(k in lower for k in ["ingestion status", "settings help", "vector status"]):
                return {
                    "reply": (
                        "### ⚙️ System & Ingestion Telemetry\n\n"
                        "• **Grounded Vector Store:** 6 standard document chunks active across Public, Internal, and Admin scopes\n"
                        "• **Active Cloud Database:** MongoDB Atlas replica-set connected with TLS encryption\n"
                        f"• **LLM Model:** `{settings.OPENAI_MODEL}` with ChatGPT-style generative AI & deterministic grounded fallback\n"
                        "• **Rate Limiting:** Active (30 requests/minute/user window)"
                    ),
                    "intent": "ADMIN_SYSTEM_STATUS",
                    "citations": [],
                    "cards": [],
                    "action_buttons": [{"text": "Open Settings", "action": "NAVIGATE", "target": "settings"}],
                    "confidence": 1.0,
                    "latency_ms": int((time.time() - start_time) * 1000)
                }

        # -------------------------------------------------------------
        # GREETING / CAPABILITIES / HELP HANDLER
        # -------------------------------------------------------------
        pure_greetings = {"hi", "hello", "hey", "hii", "hlo", "good morning", "good afternoon", "good evening", "help", "menu", "options"}
        if lower in pure_greetings or any(k in lower for k in ["what can you do", "default questions", "what questions can i ask", "how can you help"]):
            cls.log_audit(user_id, role, "ASSISTANT_HELP", "chatbot", trimmed, "SUCCESS")
            return {
                "reply": (
                    f"Hi! I am **UtilityAI ({role} Mode)**. Here are common questions and actions I can help you with right away:\n\n"
                    "**Default Questions (Documents & Procedures):**\n"
                    "• *What are the documents required to get a new connection?*\n"
                    "• *What documents are required for name ownership transfer?*\n"
                    "• *How does temporary disconnection work?*\n"
                    "• *What should I do if my electricity bill is incorrect?*\n"
                    "• *How do I report a power outage or low water pressure?*\n\n"
                    "**Live Actions & Tracking:**\n"
                    "• Apply for a **New Connection**, **Ownership Transfer**, or **Temporary Disconnection**\n"
                    "• **Track my request** or **Show all pending complaints**"
                ),
                "intent": "ASSISTANT_HELP",
                "citations": [],
                "cards": [],
                "action_buttons": [
                    {"text": "📄 Docs for New Connection", "action": "SEND_MESSAGE", "target": "What are the documents required to get a new connection?"},
                    {"text": "⚡ Apply for New Connection", "action": "SEND_MESSAGE", "target": "Apply for a new connection"},
                    {"text": "📋 Track My Request", "action": "SEND_MESSAGE", "target": "Track my request"}
                ],
                "confidence": 1.0,
                "latency_ms": int((time.time() - start_time) * 1000)
            }

        # -------------------------------------------------------------
        # DEFAULT UTILITY SOP / FAQ TOPICS NOT IN BASE 4 PDFS
        # -------------------------------------------------------------
        # Topics like Ownership Transfer, Temporary Disconnection, Load Change,
        # Gas/Telecom/Solid Waste Connection, and Helpline aren't in DOC001-DOC004 PDFs.
        # Handle them here before RAG so LLM doesn't confuse them with Electricity DOC001.
        specialized_faq = cls.get_specialized_service_faq(lower)
        if specialized_faq and is_faq:
            cls.log_audit(user_id, role, "DEFAULT_UTILITY_FAQ", trimmed, specialized_faq["intent"], "SUCCESS")
            specialized_faq["latency_ms"] = int((time.time() - start_time) * 1000)
            return cls.attach_paused_flow_reminder(specialized_faq, user_id)

        # -------------------------------------------------------------
        # GROUNDED RAG KNOWLEDGE RETRIEVAL (Strict Visibility Filter)
        # -------------------------------------------------------------
        rag_res = AgentTools.search_knowledge_base(query=trimmed, role=role)
        cls.log_audit(user_id, role, "KNOWLEDGE_RAG_SEARCH", trimmed, "RAG Retrieval", "FALLBACK" if rag_res.get("insufficient_context") else "SUCCESS")
        live_ctx = cls.build_live_context(user_id, role)

        if rag_res.get("insufficient_context"):
            faq_fallback = cls.get_default_faq_response(trimmed, role)
            if faq_fallback:
                faq_fallback["latency_ms"] = int((time.time() - start_time) * 1000)
                return cls.attach_paused_flow_reminder(faq_fallback, user_id)

            # Invoke Google Gemini / OpenRouter API in ChatGPT style with live RBAC-scoped utility & account context
            ai_prompt = f"""You are UtilityAI, an intelligent, conversational AI assistant (like ChatGPT) for TechBharat Municipal Utilities (Project C2-22).
How to answer:
1. If the user asks about their service requests, complaints, counts, or status, use ONLY the exact live facts from LIVE UTILITY & ACCOUNT CONTEXT below (never invent fake ticket IDs or fake counts).
2. Respect RBAC strictly: Customers may only see their own account stats and public SOPs; never reveal other customers' IDs or internal SCADA telemetry to a Customer.
3. If the answer is NOT in the utility documents (for example: general utility/technical knowledge, comparisons like single-phase vs three-phase, general advice, or general questions), answer naturally, clearly, and thoroughly like ChatGPT — formatted cleanly with short headings and bullet points.

{live_ctx}

USER ROLE: {role} | USER ID: {user_id}
USER QUESTION:
{trimmed}

Answer:"""

            svc_fallback = cls.format_services_and_counts_answer(trimmed, user_id, role)
            ai_answer = cls.call_llm(ai_prompt)

            if ai_answer and not ai_answer.lower().startswith("i don't have that information"):
                return cls.attach_paused_flow_reminder({
                    "reply": ai_answer,
                    "intent": "AI_GENERATED_ANSWER",
                    "citations": [{"document_id": "UTILITYAI_LIVE", "document_name": "UtilityAI Gemini Generative AI + Live DB", "page_number": 1, "text_snippet": "ChatGPT-style AI response grounded on live account state", "confidence": 0.95, "scope": "public"}],
                    "cards": [],
                    "action_buttons": cls.get_contextual_action_buttons(lower, role),
                    "confidence": 0.95,
                    "latency_ms": int((time.time() - start_time) * 1000)
                }, user_id)

            if svc_fallback:
                return cls.attach_paused_flow_reminder({
                    "reply": svc_fallback,
                    "intent": "UTILITY_SERVICES_INFO",
                    "citations": [{"document_id": "UTILITY_CATALOG", "document_name": "Utility Services & Live Account Registry", "page_number": 1, "text_snippet": "5 utility sectors, 5 service types, and live MongoDB counts", "confidence": 1.0, "scope": "public"}],
                    "cards": [],
                    "action_buttons": cls.get_contextual_action_buttons("new connection " + lower, role),
                    "confidence": 1.0,
                    "latency_ms": int((time.time() - start_time) * 1000)
                }, user_id)

            return cls.attach_paused_flow_reminder({
                "reply": "I don't have that information in the approved utility documentation. Please contact utility customer support at 1800-UTILITY or submit a formal inquiry.",
                "intent": "LOW_CONFIDENCE_FALLBACK",
                "citations": [],
                "cards": [],
                "action_buttons": [
                    {"text": "📄 Docs for New Connection", "action": "SEND_MESSAGE", "target": "What are the documents required to get a new connection?"},
                    {"text": "File an Inquiry", "action": "OPEN_REQUEST_MODAL"}
                ],
                "confidence": 0.2,
                "latency_ms": int((time.time() - start_time) * 1000)
            }, user_id)

        chunks = rag_res.get("chunks", [])
        top_chunks = chunks[:2] if len(chunks) >= 2 else chunks
        context_str = "\n\n".join([
            f"[Source: {c['document_name']} | Page: {c['page_number']}]\n{c['text_snippet'][:2000]}"
            for c in top_chunks
        ])

        llm_prompt = f"""You are UtilityAI, an intelligent, conversational AI assistant (like ChatGPT) for TechBharat Municipal Utilities (Project C2-22).
How to answer:
1. If the user asks about their service requests, complaints, counts, or status, use ONLY the exact facts from LIVE UTILITY & ACCOUNT CONTEXT below (never invent fake ticket IDs or fake numbers).
2. If the answer is covered in VERIFIED UTILITY CONTEXT (SOPs/PDFs), use those exact rules, required documents, and SLAs.
3. If the specific answer is NOT inside the PDF documents (for example: comparing single-phase vs three-phase, technical explanations, power saving tips, or general follow-up questions), answer clearly, helpfully, and thoroughly like ChatGPT using your general knowledge — formatted with clean headings and bullet points.
4. Respect RBAC strictly: never reveal another customer's tickets or internal SCADA data to a Customer.

VERIFIED UTILITY CONTEXT:
{context_str}

{live_ctx}

USER ROLE: {role} | USER ID: {user_id}
USER QUESTION:
{trimmed}

Answer:"""

        svc_fallback = cls.format_services_and_counts_answer(trimmed, user_id, role)
        if svc_fallback and any(k in lower for k in ["how many", "applied", "my electricity", "my water", "my gas"]):
            answer = cls.call_llm(llm_prompt) or svc_fallback
        else:
            answer = cls.call_llm(llm_prompt)
        if not answer or answer.lower().startswith("i don't have that information"):
            if svc_fallback:
                answer = svc_fallback
            else:
                det = cls.format_deterministic_answer(trimmed, chunks)
                answer = det

        clean_citations = []
        for c in rag_res.get("citations", []):
            name = c.get("document_name", "")
            clean_name = re.sub(r'^[A-Z0-9_\-]+\s*', '', name)
            if "Electricity New Connection" in clean_name:
                clean_name = "New Connection Guide"
            elif "Water Connection" in clean_name:
                clean_name = "Water Supply Guide"
            elif "Billing" in clean_name:
                clean_name = "Billing Dispute SOP"
            clean_citations.append({
                **c,
                "document_name": clean_name or name,
                "page_number": c.get("page_number", 1) or 1
            })

        action_buttons = cls.get_contextual_action_buttons(lower, role)

        return cls.attach_paused_flow_reminder({
            "reply": answer,
            "intent": "KNOWLEDGE_RAG",
            "citations": clean_citations,
            "cards": [],
            "action_buttons": action_buttons,
            "confidence": chunks[0]["confidence"] if chunks else 0.95,
            "latency_ms": int((time.time() - start_time) * 1000)
        }, user_id)

    @staticmethod
    def build_live_context(user_id: str, role: str) -> str:
        """Builds an RBAC-safe snapshot of live MongoDB state and supported utility services for LLM grounding."""
        db = get_database()
        lines = [
            "SUPPORTED MUNICIPAL UTILITY CATALOG:",
            "- 5 Utility Sectors: Electricity, Water, Gas, Telecom, Solid Waste",
            "- 5 Service Request Types: 1) New Connection, 2) Name / Ownership Transfer, 3) Temporary Disconnection, 4) Load Change / Tariff Upgrade, 5) Meter Inspection & Testing",
            "- Citizen Actions Supported in Chat: Apply for any service request above, Lodge a Grievance, Track Request/Complaint Status, View Live Technician GPS, Billing & Outage Help",
            "- Electricity Phase & Load Guidelines (DOC001): Single-Phase (230V, up to 5 kW) is sufficient for a 1-floor residential home with lights, fans, fridge, TV, washing machine, and 1-2 ACs. Three-Phase (415V, above 5-7 kW) is recommended for multi-floor homes, 3+ ACs simultaneously, heavy motors/lifts, EV fast chargers, or commercial premises.",
            "- Toll-Free Helpline: 1800-UTILITY"
        ]

        if role == "Customer":
            user_reqs = list(db.service_requests.find({"customer_id": user_id}).sort("created_at", -1))
            user_cmps = list(db.complaints.find({"customer_id": user_id}).sort("created_at", -1))
            active_reqs = sum(1 for r in user_reqs if r.get("status") not in ["Completed", "Resolved", "Rejected"])
            resolved_reqs = sum(1 for r in user_reqs if r.get("status") in ["Completed", "Resolved"])
            open_cmps = sum(1 for c in user_cmps if c.get("status") not in ["Resolved", "Closed"])

            # Per-utility breakdown for exact answers ("how many electricity services did I apply for?")
            req_by_util: Dict[str, int] = {}
            for r in user_reqs:
                u = (r.get("utility") or "Electricity").strip()
                req_by_util[u] = req_by_util.get(u, 0) + 1
            cmp_by_util: Dict[str, int] = {}
            for c in user_cmps:
                u = (c.get("utility") or "Electricity").strip()
                cmp_by_util[u] = cmp_by_util.get(u, 0) + 1

            lines.append(f"LIVE ACCOUNT STATS FOR CUSTOMER {user_id}:")
            lines.append(f"- Service Requests: {len(user_reqs)} total ({active_reqs} active, {resolved_reqs} resolved)")
            if req_by_util:
                lines.append("- Service Requests by Utility: " + ", ".join(f"{k}: {v}" for k, v in req_by_util.items()))
            if user_reqs:
                req_items = [
                    f"{r.get('request_id')} ({r.get('utility', 'Electricity')} - {r.get('request_type', 'Service')}: {r.get('status', 'Submitted')})"
                    for r in user_reqs[:10]
                ]
                lines.append("- Customer's Recent Service Requests: " + "; ".join(req_items))
            lines.append(f"- Complaints / Grievances: {len(user_cmps)} total ({open_cmps} open)")
            if cmp_by_util:
                lines.append("- Complaints by Utility: " + ", ".join(f"{k}: {v}" for k, v in cmp_by_util.items()))
        else:
            stats = StatsService.get_all_stats()
            inc = stats["incidents"]
            sr = stats["service_requests"]
            cmp = stats["complaints"]
            lines.append(f"LIVE SYSTEM TELEMETRY FOR STAFF ({role}):")
            lines.append(f"- Service Requests: {sr['total']} total ({sr['awaiting_acceptance']} awaiting acceptance, {sr['assigned_in_progress']} assigned/in progress, {sr['resolved']} resolved)")
            lines.append(f"- Complaints: {cmp['total']} total ({cmp['awaiting_acceptance']} awaiting, {cmp['assigned_in_progress']} assigned, {cmp['resolved']} resolved)")
            lines.append(f"- Operational SCADA Incidents: {inc['total']} total ({inc['active_outages']} active outages, {inc['critical']} critical, {inc['resolved_today']} resolved today)")

        return "\n".join(lines)

    @classmethod
    def format_services_and_counts_answer(cls, query: str, user_id: str, role: str) -> Optional[str]:
        """Deterministic grounded response for 'how many services' / service catalog / live count queries."""
        q_lower = query.lower()
        is_service_query = any(k in q_lower for k in [
            "how many service", "how many services", "how many sercices", "how many servis",
            "applied for", "services i applied", "sercices i applied", "i applied for",
            "what services", "which services", "available services", "utility services",
            "types of service", "list services", "how many request", "how many complaint",
            "service offered", "services offered", "services available", "services provided"
        ])
        if not is_service_query:
            return None

        target_util = None
        if any(k in q_lower for k in ["electricity", "power", "electric"]): target_util = "Electricity"
        elif "water" in q_lower: target_util = "Water"
        elif "gas" in q_lower: target_util = "Gas"
        elif any(k in q_lower for k in ["telecom", "broadband", "fiber"]): target_util = "Telecom"
        elif any(k in q_lower for k in ["waste", "sanitation"]): target_util = "Solid Waste"

        db = get_database()
        if role == "Customer":
            user_reqs = list(db.service_requests.find({"customer_id": user_id}).sort("created_at", -1))
            user_cmps = list(db.complaints.find({"customer_id": user_id}))
            active_reqs = sum(1 for r in user_reqs if r.get("status") not in ["Completed", "Resolved", "Rejected"])
            resolved_reqs = sum(1 for r in user_reqs if r.get("status") in ["Completed", "Resolved"])
            open_cmps = sum(1 for c in user_cmps if c.get("status") not in ["Resolved", "Closed"])

            if target_util:
                util_reqs = [r for r in user_reqs if (r.get("utility") or "").lower() == target_util.lower()]
                util_active = sum(1 for r in util_reqs if r.get("status") not in ["Completed", "Resolved", "Rejected"])
                util_resolved = sum(1 for r in util_reqs if r.get("status") in ["Completed", "Resolved"])
                req_lines = "\n".join([
                    f"• **{r.get('request_id')}** — {r.get('request_type', 'Service')} ({r.get('status', 'Submitted')})"
                    for r in util_reqs[:6]
                ]) or "• No applications found under this utility yet."
                return (
                    f"### ⚡ Your {target_util} Service Applications (`{user_id}`)\n\n"
                    f"You have applied for **{len(util_reqs)}** **{target_util}** service request(s) "
                    f"(**{util_active}** active, **{util_resolved}** resolved), out of **{len(user_reqs)}** total requests across all utilities:\n\n"
                    f"{req_lines}"
                )

            account_line = (
                f"**Your Live Account Summary (`{user_id}`):**\n"
                f"• **Your Service Requests:** **{len(user_reqs)}** total (**{active_reqs}** active, **{resolved_reqs}** resolved)\n"
                f"• **Your Open Complaints:** **{open_cmps}** (out of **{len(user_cmps)}** total)"
            )
        else:
            stats = StatsService.get_all_stats()
            sr = stats["service_requests"]
            cmp = stats["complaints"]
            account_line = (
                f"**Live System Service Registry ({role} View):**\n"
                f"• **Total Service Requests:** **{sr['total']}** (**{sr['awaiting_acceptance']}** awaiting acceptance, **{sr['assigned_in_progress']}** assigned/in progress, **{sr['resolved']}** resolved)\n"
                f"• **Total Complaints:** **{cmp['total']}** (**{cmp['awaiting_acceptance']}** open, **{cmp['resolved']}** resolved)"
            )

        return (
            "### ⚡ Municipal Utility Services Available\n\n"
            "UtilityAI supports **5 Utility Sectors** and **5 Core Service Request Workflows**:\n\n"
            "**Utility Sectors (5):**\n"
            "• **Electricity** · **Water** · **Gas** · **Telecom** · **Solid Waste**\n\n"
            "**Service Workflows (5):**\n"
            "1. **New Connection** (Domestic & Commercial)\n"
            "2. **Name / Ownership Transfer**\n"
            "3. **Temporary Disconnection**\n"
            "4. **Load Change / Tariff Upgrade**\n"
            "5. **Meter Inspection & Testing**\n\n"
            f"{account_line}"
        )

    @staticmethod
    def get_contextual_action_buttons(q_lower: str, role: str) -> List[Dict[str, str]]:
        if role != "Customer":
            return []
        if "water" in q_lower and any(k in q_lower for k in ["connection", "tap", "new"]):
            return [{"text": "💧 Apply for Water Connection", "action": "SEND_MESSAGE", "target": "Apply for a new connection"}]
        if any(k in q_lower for k in ["new connection", "electricity connection", "power connection"]):
            return [{"text": "⚡ Apply for New Connection", "action": "SEND_MESSAGE", "target": "Apply for a new connection"}]
        if any(k in q_lower for k in ["service", "services"]):
            return [
                {"text": "⚡ Apply for New Connection", "action": "SEND_MESSAGE", "target": "Apply for a new connection"},
                {"text": "📋 Track My Request", "action": "SEND_MESSAGE", "target": "Track my request"}
            ]
        if any(k in q_lower for k in ["billing", "bill", "complaint", "grievance", "outage"]):
            return [{"text": "⚠️ Lodge a Grievance", "action": "SEND_MESSAGE", "target": "I want to lodge a grievance"}]
        return []

    @classmethod
    def get_specialized_service_faq(cls, q_lower: str) -> Optional[Dict[str, Any]]:
        """Verified municipal FAQs for service categories not covered in DOC001-DOC004 PDFs."""
        if any(k in q_lower for k in ["ownership transfer", "name transfer", "transfer ownership", "change name"]):
            return {
                "reply": (
                    "For **Name / Ownership Transfer**, you will need:\n\n"
                    "• **Identity Proof:** Government Photo ID of the new owner/applicant (Aadhaar, PAN, or Voter ID)\n"
                    "• **Ownership Proof:** Registered Sale Deed, Gift Deed, Property Tax Receipt, or Legal Heir Certificate (in case of succession)\n"
                    "• **No Objection Certificate (NOC):** Signed NOC from the previous registered consumer (or Death Certificate if applicable)\n"
                    "• **Dues Clearance:** Latest paid utility bill confirming zero pending arrears\n"
                    "• **Application:** Completed Name Transfer request with existing Consumer/Service ID"
                ),
                "intent": "FAQ_OWNERSHIP_TRANSFER",
                "citations": [{"document_id": "SOP_CRM_002", "document_name": "Customer Ownership Transfer Policy", "page_number": 1, "text_snippet": "Mandatory documents for name/ownership transfer", "confidence": 1.0, "scope": "public"}],
                "cards": [],
                "action_buttons": [{"text": "📝 Start Name Ownership Transfer", "action": "SEND_MESSAGE", "target": "Name ownership transfer"}],
                "confidence": 1.0
            }

        if any(k in q_lower for k in ["temporary disconnect", "temporary disconnection", "pause connection", "suspend connection"]):
            return {
                "reply": (
                    "For **Temporary Disconnection**, here are the requirements and rules:\n\n"
                    "• **Required Documents:** Government ID proof of the account holder and latest paid bill copy\n"
                    "• **Zero Arrears:** All outstanding utility dues must be cleared prior to disconnection\n"
                    "• **Duration Limit:** Connections can be temporarily suspended for up to **6 months** (renewable upon request)\n"
                    "• **Billing During Suspension:** Variable consumption billing stops; only minimal fixed meter rent applies\n"
                    "• **Reconnection:** Request reactivation anytime using your Consumer ID after paying the standard reconnection fee"
                ),
                "intent": "FAQ_TEMP_DISCONNECTION",
                "citations": [{"document_id": "SOP_CRM_003", "document_name": "Temporary Disconnection Guidelines", "page_number": 1, "text_snippet": "Temporary disconnection eligibility and billing rules", "confidence": 1.0, "scope": "public"}],
                "cards": [],
                "action_buttons": [{"text": "⏸️ Request Temporary Disconnection", "action": "SEND_MESSAGE", "target": "Temporary disconnection"}],
                "confidence": 1.0
            }

        if any(k in q_lower for k in ["load change", "tariff upgrade", "increase load", "change load"]):
            return {
                "reply": (
                    "For **Load Change / Tariff Upgrade**, please prepare:\n\n"
                    "• **Identity Proof:** Consumer's Government Photo ID (Aadhaar/PAN)\n"
                    "• **Consumer Account Details:** Existing Meter Serial Number / Service ID and latest paid bill\n"
                    "• **Wiring Safety Report:** Completion & test certificate from a licensed electrical contractor (mandatory for load upgrades above 5 kW or 3-phase conversion)\n"
                    "• **Additional Security Deposit:** Differential refundable deposit based on the revised kW sanction"
                ),
                "intent": "FAQ_LOAD_CHANGE",
                "citations": [{"document_id": "DOC001", "document_name": "New Connection & Load Guide", "page_number": 1, "text_snippet": "Load revision and contractor safety certificate requirements", "confidence": 1.0, "scope": "public"}],
                "cards": [],
                "action_buttons": [{"text": "⚡ Apply for Load Change", "action": "SEND_MESSAGE", "target": "Load change"}],
                "confidence": 1.0
            }

        if any(k in q_lower for k in ["gas connection", "natural gas", "gas document", "lpg"]):
            return {
                "reply": (
                    "For a **New Natural Gas Connection**, you need:\n\n"
                    "• **Proof of Identity & Residence:** Aadhaar Card, Passport, or recent Electricity Bill\n"
                    "• **Property Ownership / Tenancy:** Registered Sale Deed, Property Tax Receipt, or Rent Agreement with Owner NOC\n"
                    "• **Safety Inspection:** Kitchen ventilation inspection & pressure regulator safety clearance\n"
                    "• **Subscriber Deposit:** Completed gas subscriber form and refundable security deposit"
                ),
                "intent": "FAQ_GAS_CONNECTION",
                "citations": [{"document_id": "SOP_GAS_001", "document_name": "Municipal Gas Connection Guide", "page_number": 1, "text_snippet": "Natural gas connection documentation and safety check", "confidence": 1.0, "scope": "public"}],
                "cards": [],
                "action_buttons": [{"text": "🔥 Apply for Gas Connection", "action": "SEND_MESSAGE", "target": "Apply for a new connection"}],
                "confidence": 1.0
            }

        if any(k in q_lower for k in ["helpline", "support number", "customer care", "contact number", "toll free"]):
            return {
                "reply": (
                    "### 📞 Utility Customer Support & Escalation\n\n"
                    "• **24x7 Toll-Free Helpline:** `1800-UTILITY`\n"
                    "• **Online Tracking:** Check live ticket and technician GPS status using your `SRXXXXXX` or `CMPXXXXXX` ID\n"
                    "• **Escalation SLA:** New connection applications pending beyond **7 working days** post-inspection are automatically escalated to the **Divisional Engineer**"
                ),
                "intent": "FAQ_SUPPORT_HELPLINE",
                "citations": [{"document_id": "DOC001", "document_name": "Citizen Support & Escalation Guide", "page_number": 1, "text_snippet": "Helpline and Divisional Engineer escalation rules", "confidence": 1.0, "scope": "public"}],
                "cards": [],
                "action_buttons": [],
                "confidence": 1.0
            }

        return None

    @classmethod
    def get_default_faq_response(cls, query: str, role: str) -> Optional[Dict[str, Any]]:
        q_lower = query.lower()
        answer = cls.format_deterministic_answer(query, [])
        if answer.lower().startswith("i don't have that information"):
            return None
        return {
            "reply": answer,
            "intent": "DEFAULT_UTILITY_FAQ",
            "citations": [{"document_id": "DOC001", "document_name": "Approved Utility Citizen Guides", "page_number": 1, "text_snippet": "Verified municipal SOPs and required documents", "confidence": 0.95, "scope": "public"}],
            "cards": [],
            "action_buttons": cls.get_contextual_action_buttons(q_lower, role),
            "confidence": 0.95
        }

    @classmethod
    def format_deterministic_answer(cls, query: str, chunks: List[Dict[str, Any]]) -> str:
        q_lower = query.lower()

        if any(k in q_lower for k in ["single phase", "single-phase", "1 phase", "1-phase", "three phase", "three-phase", "3 phase", "3-phase", "one phase", "one floor", "1 floor"]):
            return (
                "### ⚡ Single-Phase vs Three-Phase Connection Guide (`DOC001`)\n\n"
                "• **Yes — Single-Phase (230V, up to 5 kW) is normally sufficient for 1 floor:** Ideal for a standard single-floor residential home running lights, ceiling fans, TV, refrigerator, washing machine, and 1–2 ACs.\n"
                "• **When to choose Three-Phase (415V, above 5–7 kW):** Recommended if your total load exceeds **5–7 kW** — such as multi-floor buildings, running 3+ ACs simultaneously, heavy water pumps/lifts, EV fast chargers, or commercial setups.\n"
                "• **Inspection Check:** During the **48–72 hour** site feasibility review, our field engineer will also confirm load balance and meter capacity for your premises."
            )

        if any(k in q_lower for k in ["ownership transfer", "name transfer", "transfer ownership", "change name"]):
            return cls.get_specialized_service_faq(q_lower)["reply"]

        if any(k in q_lower for k in ["temporary disconnect", "temporary disconnection", "pause connection"]):
            return cls.get_specialized_service_faq(q_lower)["reply"]

        if any(k in q_lower for k in ["load change", "tariff upgrade", "increase load"]):
            return cls.get_specialized_service_faq(q_lower)["reply"]

        if any(k in q_lower for k in ["gas connection", "natural gas", "gas document", "lpg"]) or ("gas" in q_lower and "document" in q_lower):
            return cls.get_specialized_service_faq("gas connection")["reply"]

        if "water" in q_lower and any(k in q_lower for k in ["connection", "supply", "document", "pipeline", "tap", "pressure"]):
            if "pressure" in q_lower or "contamination" in q_lower or "discolored" in q_lower:
                return (
                    "For **Low Water Pressure & Contamination Reporting** (`DOC003`):\n\n"
                    "• **Reporting:** Submit your Ward (Ward 1–40) and street name via complaint filing\n"
                    "• **Investigation SLA:** Low supply complaints are investigated within **24 hours**\n"
                    "• **Contamination:** Do not consume discolored water; municipal flushing teams are dispatched upon registration"
                )
            return (
                "For a **New Water Connection** (`DOC003`), you need:\n\n"
                "• **Proof of Identity:** Government ID proof (Aadhaar or Voter ID)\n"
                "• **Ownership & Building Docs:** Property Tax Assessment / Sale Deed & approved municipal building plan\n"
                "• **Road-Cutting Permission:** Required if pipeline trenching / asphalt excavation is needed\n"
                "• **Technical Timeline:** Municipal engineers inspect main water pressure within **5 working days**"
            )

        if any(k in q_lower for k in [
            "electricity connection", "new connection", "electricity document", "power connection",
            "documents required", "documents are required", "documents are requried", "document required", "documents needed"
        ]):
            return (
                "To apply for a **New Electricity Connection** (`DOC001`), the following mandatory documents are required:\n\n"
                "• **Proof of Identity:** Government-issued Photo ID (Aadhaar Card, Passport, Voter ID Card, or PAN Card)\n"
                "• **Proof of Address / Ownership:** Registered Sale Deed, Title Deed, Property Tax Receipt, or Valid Lease / Tenancy Agreement with Owner NOC\n"
                "• **Occupancy Proof:** Recent municipal assessment order or building permit approval certificate\n"
                "• **Application & Safety Test Report:** Completed application form along with a wiring test report from an authorized licensed electrical contractor\n\n"
                "**Inspection & Timeline:** Site feasibility inspection is scheduled within **48 to 72 business hours** after fee deposit.\n"
                "*(Note: For a **New Water Connection**, you also need Property Tax Assessment, municipal building plan, and road-cutting permission if trenching is required.)*"
            )

        if any(k in q_lower for k in ["outage", "blackout", "power cut", "restoration", "fallen cable"]):
            return (
                "For **Power Outage Reporting & Safety** (`DOC004`):\n\n"
                "• **Initial Check:** Check if neighborhood streetlights or adjacent homes have power to distinguish a fuse trip from a feeder outage\n"
                "• **Safety Warning:** Stay at least **10 meters away** from fallen overhead cables or damaged distribution boxes\n"
                "• **Restoration Timelines:** Local 11kV feeder trips are restored in **1–2 hours**; transformer (DTR) replacements take **4–8 hours**"
            )

        if any(k in q_lower for k in ["meter inspection", "meter testing", "burnt meter", "meter defect", "meter running fast"]):
            return (
                "For **Meter Inspection & Burnt Meter Replacement** (`DOC002`):\n\n"
                "• **When to File:** Report a *Meter Complaint* if the LCD display is blank, blinking abnormally, or running fast\n"
                "• **Dispatch SLA:** Authorized field inspection crew arrives within **3 business days**\n"
                "• **Free Replacement:** Verified defective or voltage-burnt meters are replaced **free of charge** if no seal tampering is observed"
            )

        if any(k in q_lower for k in ["billing", "tariff", "bill incorrect", "bill is incorrect", "dispute bill", "electricity bill", "high bill", "grace period", "payment"]):
            return (
                "For **Billing Disputes & Payment Rules** (`DOC002`):\n\n"
                "• **Verification:** Note your 6-digit cumulative kWh reading from the meter LCD alongside your latest bill\n"
                "• **Provisional Freeze:** Late payment surcharge is frozen while a Billing Officer reviews your dispute\n"
                "• **Payments & Grace Period:** Pay via UPI, Net Banking, or counters; a **15-day grace period** applies from bill generation"
            )

        if any(k in q_lower for k in ["complaint", "grievance", "dispute", "register complaint"]):
            return (
                "To **register a utility complaint**, please have:\n\n"
                "• Consumer account number or meter serial number\n"
                "• Utility department category (Electricity, Water, Gas, or Telecom)\n"
                "• Specific description of the outage, meter issue, or billing discrepancy\n"
                "• Premises location / Ward number for technician dispatch"
            )

        if chunks and len(chunks) > 0:
            snippet = chunks[0].get("text_snippet", "")
            # Strip raw header prefixes so we never dump truncated document metadata
            cleaned = re.sub(r'^.*?(?:Scope:\s*[^\n\|]+\s*\|?\s*)', '', snippet, flags=re.IGNORECASE).strip()
            cleaned = re.sub(r'TECHBHARAT ELECTRICITY [A-Z\s&]+SOP[:\s]*', '', cleaned).strip()
            sentences = [s.strip() for s in re.split(r'(?<=[.!?])\s+', cleaned) if len(s.strip()) > 25]
            if sentences:
                return f"### 📄 From Approved Documentation ({chunks[0].get('document_name', 'Utility SOP')})\n\n" + "\n".join(f"• {s}" for s in sentences[:4])

        return "I don't have that information in the approved utility documentation. Please contact utility customer support at 1800-UTILITY."

    @classmethod
    def call_llm(cls, prompt: str) -> Optional[str]:
        api_key = (settings.OPENAI_API_KEY or "").strip()
        if not api_key:
            return None

        # Native Google Gemini API support for Google API keys (AQ.* / AIza*)
        is_google_key = (
            api_key.startswith("AQ.")
            or api_key.startswith("AIza")
            or ("generativelanguage.googleapis.com" in (settings.OPENAI_BASE_URL or "") and not api_key.startswith("sk-"))
        )
        if is_google_key:
            configured = (settings.OPENAI_MODEL or "gemini-3.5-flash-lite").replace("google/", "")
            google_candidates: List[str] = []
            for m in ["gemini-3.5-flash-lite", configured, "gemini-flash-latest", "gemini-3-flash-preview"]:
                if m and m not in google_candidates and m != "gemini-2.5-flash":
                    google_candidates.append(m)

            base = "https://generativelanguage.googleapis.com/v1beta"
            for model in google_candidates:
                try:
                    response = requests.post(
                        f"{base}/models/{model}:generateContent",
                        headers={
                            "x-goog-api-key": api_key,
                            "Content-Type": "application/json",
                        },
                        json={
                            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
                            "generationConfig": {
                                "temperature": 0.3,
                                "maxOutputTokens": 800,
                            },
                        },
                        timeout=20.0,
                    )
                    if response.status_code == 200:
                        data = response.json()
                        cands = data.get("candidates") or []
                        if cands:
                            parts = (cands[0].get("content") or {}).get("parts") or []
                            text = "".join(p.get("text", "") for p in parts).strip()
                            if text:
                                return text
                    else:
                        print(f"Gemini [{model}] status {response.status_code}: {response.text[:180]}")
                except Exception as e:
                    print(f"Gemini [{model}] call exception: {e}")
            return None

        # OpenRouter / OpenAI-compatible support for sk-or-* / sk-* keys
        base_url = "https://openrouter.ai/api/v1" if api_key.startswith("sk-or-") else (settings.OPENAI_BASE_URL or "https://openrouter.ai/api/v1").rstrip("/")
        if "generativelanguage.googleapis.com" in base_url:
            base_url = "https://openrouter.ai/api/v1"

        configured = (settings.OPENAI_MODEL or "openrouter/free").strip()
        candidates: List[str] = []
        if configured and configured not in ("google/gemini-2.5-flash", "google/gemini-2.0-flash-001", "gemini-3.5-flash-lite", "gemini-2.5-flash"):
            candidates.append(configured)
        for m in [
            "openrouter/free",
            "nvidia/nemotron-3.5-lightning:free",
            "nvidia/nemotron-3.5-super-vl:free",
            "google/gemma-4-31b-it:free",
        ]:
            if m not in candidates:
                candidates.append(m)

        for model in candidates:
            try:
                response = requests.post(
                    f"{base_url}/chat/completions",
                    headers={
                        "Authorization": f"Bearer {api_key}",
                        "Content-Type": "application/json",
                        "HTTP-Referer": "https://c2-22.techbharat.org",
                        "X-Title": "TechBharat Utility Assistant"
                    },
                    json={
                        "model": model,
                        "messages": [{"role": "user", "content": prompt}],
                        "temperature": 0.3,
                        "max_tokens": 800
                    },
                    timeout=20.0
                )
                if response.status_code == 200:
                    data = response.json()
                    if data.get("choices") and data["choices"][0].get("message"):
                        msg = data["choices"][0]["message"]
                        content = (msg.get("content") or "").strip()
                        if content:
                            return content
                else:
                    print(f"OpenRouter [{model}] status {response.status_code}: {response.text[:180]}")
            except Exception as e:
                print(f"OpenRouter [{model}] call exception: {e}")
        return None
