"""
StatsService: Single Source of Truth for UtilityAI operational metrics,
dashboard KPIs, AI summaries, and chatbot responses.
"""
from datetime import datetime
from typing import Dict, Any, List, Optional
import re
from app.database.mongo import get_database

class StatsService:
    # -------------------------------------------------------------
    # Shared Canonical Status & Severity Definitions
    # -------------------------------------------------------------
    STATUS_AWAITING_ACCEPTANCE = ["Submitted", "Pending", "Open", "submitted", "pending", "open"]
    STATUS_ASSIGNED_IN_PROGRESS = [
        "Assigned", "In Progress", "assigned", "in progress", 
        "Under Investigation", "Crew assigned", "Inspection started", 
        "Monitoring ongoing", "under investigation"
    ]
    STATUS_RESOLVED = [
        "Resolved", "Completed", "Repair completed", "Closed",
        "resolved", "completed", "closed"
    ]
    SEVERITY_CRITICAL = ["Critical", "critical", "P4"]

    @classmethod
    def get_database(cls):
        return get_database()

    @classmethod
    def get_all_stats(cls) -> Dict[str, Any]:
        """
        Unified computation returning synchronized KPIs for dashboards,
        the AI summary generator, and the chatbot.
        """
        db = cls.get_database()
        today_date = datetime.now().strftime("%d %b %Y")
        today_iso = datetime.now().strftime("%Y-%m-%d")

        # 1. Operational Incidents
        total_incidents = db.operational_logs.count_documents({})
        active_outages = db.operational_logs.count_documents({
            "status": {"$nin": cls.STATUS_RESOLVED}
        })
        critical_incidents = db.operational_logs.count_documents({
            "severity": {"$in": ["Critical", "critical"]},
            "status": {"$nin": cls.STATUS_RESOLVED}
        })
        major_incidents = db.operational_logs.count_documents({
            "severity": {"$in": ["Major", "major", "High", "high"]},
            "status": {"$nin": cls.STATUS_RESOLVED}
        })
        resolved_today = db.operational_logs.count_documents({
            "status": {"$in": cls.STATUS_RESOLVED}
        })
        minor_incidents = max(total_incidents - critical_incidents - major_incidents, 0)

        # 2. Service Requests
        total_requests = db.service_requests.count_documents({})
        requests_awaiting = db.service_requests.count_documents({
            "status": {"$in": cls.STATUS_AWAITING_ACCEPTANCE}
        })
        requests_assigned = db.service_requests.count_documents({
            "status": {"$in": cls.STATUS_ASSIGNED_IN_PROGRESS}
        })
        requests_resolved = db.service_requests.count_documents({
            "status": {"$in": cls.STATUS_RESOLVED}
        })

        # 3. Complaints
        total_complaints = db.complaints.count_documents({})
        complaints_awaiting = db.complaints.count_documents({
            "status": {"$in": cls.STATUS_AWAITING_ACCEPTANCE}
        })
        complaints_assigned = db.complaints.count_documents({
            "status": {"$in": cls.STATUS_ASSIGNED_IN_PROGRESS}
        })
        complaints_resolved = db.complaints.count_documents({
            "status": {"$in": cls.STATUS_RESOLVED}
        })

        return {
            "date": today_date,
            "iso_date": today_iso,
            "incidents": {
                "total": total_incidents,
                "active_outages": active_outages,
                "critical": critical_incidents,
                "major": major_incidents,
                "minor": minor_incidents,
                "resolved_today": resolved_today
            },
            "service_requests": {
                "total": total_requests,
                "awaiting_acceptance": requests_awaiting,
                "assigned_in_progress": requests_assigned,
                "resolved": requests_resolved
            },
            "complaints": {
                "total": total_complaints,
                "awaiting_acceptance": complaints_awaiting,
                "assigned_in_progress": complaints_assigned,
                "resolved": complaints_resolved
            }
        }

    @classmethod
    def execute_dynamic_query(cls, user_message: str, user_id: str, role: str) -> Optional[Dict[str, Any]]:
        """
        Extracts entity, status, severity, ward, utility, and staff filters from
        the user message and queries MongoDB. Returns structured table/cards.
        """
        db = cls.get_database()
        msg = user_message.strip()
        lower = msg.lower()

        # Do not intercept informational / FAQ / SOP questions as live database queries
        faq_markers = [
            "document", "documents", "requried", "required", "needed",
            "requirement", "requirements", "eligibility", "eligible",
            "how to", "how do i", "how can i", "how does", "how long", "how much",
            "what to do", "what should i do", "procedure", "process", "steps to", "steps for",
            "fee", "fees", "cost", "charges", "deposit", "tariff slab", "grace period",
            "safety", "rule", "rules", "guideline", "guidelines", "faq", "explain", "why is",
            "can i", "should i", "sufficient", "enough"
        ]
        if any(m in lower for m in faq_markers):
            return None

        # Check if the query is asking to list or show data
        data_query_keywords = [
            "list", "show", "get", "display", "fetch", "find", "view",
            "what are", "how many", "all complaints", "all cases", "all requests",
            "all incidents", "pending", "resolved", "assigned", "critical"
        ]
        
        # Determine target collection / entity
        is_complaint = any(k in lower for k in ["complaint", "grievance", "grievances", "complaints"])
        is_request = any(k in lower for k in ["service request", "service requests", "requests", "request"])
        is_incident = any(k in lower for k in ["incident", "incidents", "outage", "outages"])
        is_generic_case = any(k in lower for k in ["case", "cases"])

        if not (is_complaint or is_request or is_incident or is_generic_case):
            return None

        # Build mongo filter
        mongo_filter: Dict[str, Any] = {}

        # 1. Status Filter - check unresolved/pending BEFORE resolved to avoid substring match
        status_label = None
        if any(k in lower for k in ["unresolved", "pending", "awaiting", "open", "submitted", "not resolved"]):
            if is_incident:
                mongo_filter["status"] = {"$nin": cls.STATUS_RESOLVED}
            else:
                mongo_filter["status"] = {"$in": cls.STATUS_AWAITING_ACCEPTANCE}
            status_label = "Pending / Unresolved"
        elif any(k in lower for k in ["successfully resolved", "resolved", "closed", "completed", "repaired"]):
            mongo_filter["status"] = {"$in": cls.STATUS_RESOLVED}
            status_label = "Resolved"
        elif any(k in lower for k in ["assigned", "in progress", "investigation", "under investigation"]):
            mongo_filter["status"] = {"$in": cls.STATUS_ASSIGNED_IN_PROGRESS}
            status_label = "Assigned / In Progress"

        # 2. Severity / Priority Filter
        severity_label = None
        if "critical" in lower:
            if is_incident:
                mongo_filter["severity"] = {"$in": ["Critical", "critical"]}
            else:
                mongo_filter["priority"] = {"$in": ["Critical", "critical"]}
            severity_label = "Critical"
        elif "high" in lower or "major" in lower:
            if is_incident:
                mongo_filter["severity"] = {"$in": ["High", "high", "Major", "major"]}
            else:
                mongo_filter["priority"] = {"$in": ["High", "high"]}
            severity_label = "High"

        # 3. Utility Filter
        utility_label = None
        if any(k in lower for k in ["electricity", "power"]):
            mongo_filter["utility"] = {"$regex": r"^(Electricity|Power)", "$options": "i"}
            utility_label = "Electricity"
        elif "water" in lower:
            mongo_filter["utility"] = {"$regex": r"^Water", "$options": "i"}
            utility_label = "Water"
        elif "gas" in lower:
            mongo_filter["utility"] = {"$regex": r"^Gas", "$options": "i"}
            utility_label = "Gas"
        elif any(k in lower for k in ["telecom", "broadband", "fiber"]):
            mongo_filter["utility"] = {"$regex": r"^Telecom", "$options": "i"}
            utility_label = "Telecom"
        elif any(k in lower for k in ["waste", "sanitation", "garbage"]):
            mongo_filter["utility"] = {"$regex": r"^(Waste|Solid Waste|Sanitation)", "$options": "i"}
            utility_label = "Solid Waste"

        # 4. Ward Filter (e.g., "Ward 11", "Ward 3")
        ward_match = re.search(r'\bward\s*(\d+)\b', lower)
        if ward_match:
            ward_num = ward_match.group(1)
            ward_str = f"Ward {ward_num}"
            if is_incident:
                mongo_filter["affected_area"] = {"$regex": rf"Ward\s*{ward_num}\b", "$options": "i"}
            else:
                mongo_filter["service_location"] = {"$regex": rf"Ward\s*{ward_num}\b", "$options": "i"}

        # 5. Assigned Staff / Person Name (e.g. "Rajesh Kumar")
        name_match = re.search(r'(?:for|assigned to|technician)\s+([A-Z][a-z]+(?:\s+[A-Z][a-z]+)?)', msg)
        if name_match:
            staff_name = name_match.group(1).strip()
            # Find staff ID or search technician_name / assigned_staff_id
            mongo_filter["$or"] = [
                {"technician_name": {"$regex": staff_name, "$options": "i"}},
                {"assigned_staff_id": {"$regex": staff_name, "$options": "i"}},
                {"reported_by_staff_id": {"$regex": staff_name, "$options": "i"}}
            ]

        # 6. Role-Based Access Isolation (RBAC):
        # Customer role can ONLY view their own complaints / requests
        if role == "Customer":
            if is_complaint:
                mongo_filter["customer_id"] = user_id
            elif is_request:
                mongo_filter["customer_id"] = user_id
            elif is_incident:
                # Incidents: public ward filter allowed
                pass

        # Select collection
        if is_incident or (is_generic_case and not is_complaint and not is_request and (severity_label or "outage" in lower)):
            collection_name = "operational_logs"
            collection = db.operational_logs
            id_field = "log_id"
            desc_field = "description"
            title = "Operational Incidents & Outages"
            endpoint = "/api/operations/logs"
        elif is_complaint:
            collection_name = "complaints"
            collection = db.complaints
            id_field = "complaint_id"
            desc_field = "description"
            title = "Citizen Grievances & Complaints"
            endpoint = "/api/complaints"
        else: # is_request or generic case
            collection_name = "service_requests"
            collection = db.service_requests
            id_field = "request_id"
            desc_field = "description"
            title = "Service Requests"
            endpoint = "/api/requests"

        total_matching = collection.count_documents(mongo_filter)
        records = list(collection.find(mongo_filter).sort("created_at", -1).limit(15))

        # Build clean formatted text and table
        applied_desc = []
        if status_label: applied_desc.append(f"Status: **{status_label}**")
        if severity_label: applied_desc.append(f"Severity: **{severity_label}**")
        if utility_label: applied_desc.append(f"Utility: **{utility_label}**")
        if ward_match: applied_desc.append(f"Location: **Ward {ward_match.group(1)}**")
        if name_match: applied_desc.append(f"Staff: **{name_match.group(1)}**")

        filter_summary_str = f" ({', '.join(applied_desc)})" if applied_desc else ""

        if total_matching == 0:
            return {
                "reply": f"No records found matching your criteria{filter_summary_str} in the **{title}** registry. All numbers are verified strictly against live database records.",
                "intent": "DYNAMIC_QUERY_EMPTY",
                "citations": [{"document_id": collection_name.upper(), "document_name": f"MongoDB {collection_name}", "page_number": 1, "text_snippet": f"Filter: {mongo_filter}", "confidence": 1.0, "scope": "db"}],
                "cards": [],
                "total_count": 0,
                "showing_count": 0
            }

        shown_count = len(records)
        lines = [
            f"### 📋 {title} Query Results",
            f"Found **{total_matching}** record(s){filter_summary_str}. Showing **{shown_count} of {total_matching}** records:\n"
        ]

        table_rows = []
        for r in records:
            tid = r.get(id_field) or r.get("incident_id") or r.get("complaint_id") or r.get("request_id", "N/A")
            util = r.get("utility") or r.get("incident_type") or "Utility"
            st = r.get("status", "Open")
            sev = r.get("severity") or r.get("priority", "Medium")
            loc = r.get("affected_area") or r.get("service_location", "")
            assigned = r.get("technician_name") or r.get("assigned_staff_id") or r.get("reported_by_staff_id", "Unassigned")
            desc = r.get(desc_field) or r.get("summary", "")
            
            lines.append(f"• **{tid}** [{util}] — **{st}** (Priority: {sev}) | Location: {loc} | Staff: {assigned}")
            if desc:
                lines.append(f"  *Details:* {desc[:120]}")

            table_rows.append({
                "id": tid,
                "utility": util,
                "status": st,
                "priority": sev,
                "location": loc,
                "assignee": assigned,
                "description": desc
            })

        lines.append(f"\n*Source: Verified live MongoDB `{collection_name}` records | Endpoint: `{endpoint}`*")

        action_buttons = []
        if role in ["Employee", "Technician", "Administrator"] and table_rows:
            first_row = table_rows[0]
            fid = first_row["id"]
            fst = (first_row["status"] or "").lower()
            if collection_name == "service_requests":
                if any(k in fst for k in ["submitted", "open", "pending", "awaiting"]):
                    action_buttons.append({"text": f"✅ Accept & Assign: {fid}", "action": "SEND_MESSAGE", "target": f"Accept and assign {fid} to Rajesh Kumar"})
                    action_buttons.append({"text": f"Assign to Suresh Rao", "action": "SEND_MESSAGE", "target": f"Assign {fid} to Suresh Rao"})
                elif any(k in fst for k in ["assigned", "progress"]):
                    action_buttons.append({"text": f"🚀 Mark In Progress: {fid}", "action": "SEND_MESSAGE", "target": f"Mark {fid} as In Progress"})
                    action_buttons.append({"text": f"🎉 Mark Completed: {fid}", "action": "SEND_MESSAGE", "target": f"Mark {fid} as Completed"})
            elif collection_name == "complaints":
                if any(k in fst for k in ["submitted", "open", "pending"]):
                    action_buttons.append({"text": f"🛡️ Accept Complaint: {fid}", "action": "SEND_MESSAGE", "target": f"Accept complaint {fid}"})
                    action_buttons.append({"text": f"Resolve: {fid}", "action": "SEND_MESSAGE", "target": f"Resolve complaint {fid}"})
            elif collection_name == "operational_logs":
                if "resolved" not in fst:
                    action_buttons.append({"text": f"Mark Resolved: {fid}", "action": "SEND_MESSAGE", "target": f"Resolve incident {fid}"})
        elif role == "Customer":
            action_buttons = [
                {"text": "⚡ Apply for New Connection", "action": "SEND_MESSAGE", "target": "Apply for a new connection"},
                {"text": "📝 Name Ownership Transfer", "action": "SEND_MESSAGE", "target": "Name ownership transfer"},
                {"text": "⏸️ Temporary Disconnection", "action": "SEND_MESSAGE", "target": "Temporary disconnection"},
                {"text": "🛡️ Lodge Grievance", "action": "SEND_MESSAGE", "target": "I want to lodge a grievance"}
            ]

        return {
            "reply": "\n".join(lines),
            "intent": "DYNAMIC_DATA_QUERY",
            "citations": [
                {
                    "document_id": collection_name.upper(),
                    "document_name": f"MongoDB {collection_name}",
                    "page_number": 1,
                    "text_snippet": f"Live query returned {total_matching} records",
                    "confidence": 1.0,
                    "scope": "live_db"
                }
            ],
            "cards": [
                {
                    "type": "DATA_TABLE",
                    "collection": collection_name,
                    "title": title,
                    "total_count": total_matching,
                    "showing_count": shown_count,
                    "filter_summary": ", ".join(applied_desc) if applied_desc else "All Records",
                    "rows": table_rows
                }
            ],
            "action_buttons": action_buttons,
            "total_count": total_matching,
            "showing_count": shown_count
        }
