import base64
import time
from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel
from typing import Dict, Any, List, Optional
from app.security.firebase_auth import get_current_user, require_verified_user, require_role
from app.security.rbac import UserRole
from app.schemas.requests import DocumentIngestRequest, SearchQueryRequest
from app.rag.ingestion import PDFIngestionPipeline
from app.rag.vector_store import KnowledgeVectorStore
from app.database.mongo import get_database

router = APIRouter(prefix="/knowledge", tags=["Knowledge Base & RAG"])

class DocumentFileUploadRequest(BaseModel):
    filename: str
    file_base64: str
    title: Optional[str] = None
    scope: str = "public"
    utility: str = "Electricity"
    version: str = "2026.1"

@router.post("/ingest", response_model=Dict[str, Any], status_code=status.HTTP_201_CREATED)
async def ingest_document(
    payload: DocumentIngestRequest,
    current_user: Dict[str, Any] = Depends(require_role([UserRole.ADMINISTRATOR]))
):
    """
    Ingests a new utility circular or SOP document into ChromaDB / Vector Store.
    Restricted to Administrator role.
    """
    vector_store = KnowledgeVectorStore.get_instance()
    doc_id = payload.document_id or f"DOC_ING_{int(time.time())}"
    raw_content = payload.content or payload.text_content or f"Utility Operational Document: {payload.title}"
    if PDFIngestionPipeline.is_corrupted_binary(raw_content):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Binary PDF stream detected. Please upload PDFs using the multipart /knowledge/upload endpoint so text can be extracted cleanly."
        )
    raw_content = PDFIngestionPipeline.clean_text(raw_content)

    doc_entry = {
        "document_id": doc_id,
        "title": payload.title,
        "content": raw_content,
        "scope": payload.scope,
        "utility": payload.utility,
        "version": payload.version,
        "uploaded_by": current_user["user_id"]
    }

    vector_store.add_document(doc_entry)

    # Log audit
    db = get_database()
    db.audit_logs.insert_one({
        "audit_id": f"AUD_{int(time.time() * 1000)}",
        "user_id": current_user["user_id"],
        "role": current_user["role"],
        "action": "INGEST_KNOWLEDGE_DOC",
        "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
        "resource": doc_id,
        "details": f"Ingested {payload.title} ({payload.scope})",
        "status": "SUCCESS"
    })

    return {
        "success": True,
        "document_id": doc_id,
        "message": f"Document '{payload.title}' successfully tokenized, chunked, and indexed into the vector store."
    }

@router.post("/upload", response_model=Dict[str, Any], status_code=status.HTTP_201_CREATED)
async def upload_document_file(
    payload: DocumentFileUploadRequest,
    current_user: Dict[str, Any] = Depends(require_role([UserRole.ADMINISTRATOR]))
):
    """
    Accepts a base64-encoded PDF/TXT/MD file upload, extracts clean text using PyMuPDF,
    chunks it, and indexes it into the Knowledge Vector Store.
    """
    try:
        raw_b64 = payload.file_base64.split(",", 1)[-1]
        raw_bytes = base64.b64decode(raw_b64)
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid base64 file payload: {str(e)}"
        )

    filename = payload.filename or "uploaded_document.pdf"
    doc_title = payload.title or filename

    is_pdf = filename.lower().endswith(".pdf") or raw_bytes.startswith(b"%PDF-")
    if is_pdf:
        try:
            pages = PDFIngestionPipeline.extract_text_from_bytes(raw_bytes)
        except Exception as e:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Failed to parse PDF file '{filename}': {str(e)}"
            )
        extracted_text = "\n\n".join(p["text"] for p in pages).strip()
        if not extracted_text:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"No selectable text could be extracted from '{filename}'. Please upload a text-based PDF or .txt/.md document."
            )
    else:
        extracted_text = PDFIngestionPipeline.clean_text(raw_bytes.decode("utf-8", errors="ignore"))
        if not extracted_text or PDFIngestionPipeline.is_corrupted_binary(extracted_text):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Uploaded file does not contain readable UTF-8 text."
            )

    vector_store = KnowledgeVectorStore.get_instance()
    doc_id = f"DOC_UPL_{int(time.time() * 1000)}"
    doc_entry = {
        "document_id": doc_id,
        "title": doc_title,
        "content": extracted_text,
        "scope": payload.scope.lower(),
        "utility": payload.utility,
        "version": payload.version,
        "uploaded_by": current_user["user_id"]
    }
    vector_store.add_document(doc_entry)

    db = get_database()
    db.audit_logs.insert_one({
        "audit_id": f"AUD_{int(time.time() * 1000)}",
        "user_id": current_user["user_id"],
        "role": current_user["role"],
        "action": "UPLOAD_KNOWLEDGE_DOC",
        "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
        "resource": doc_id,
        "details": f"Uploaded & extracted {doc_title} ({payload.scope})",
        "status": "SUCCESS"
    })

    return {
        "success": True,
        "document_id": doc_id,
        "extracted_chars": len(extracted_text),
        "message": f"Document '{doc_title}' cleanly extracted ({len(extracted_text)} chars) and indexed into the vector store."
    }

@router.post("/search", response_model=Dict[str, Any])
async def search_knowledge(
    payload: SearchQueryRequest,
    current_user: Dict[str, Any] = Depends(get_current_user)
):
    """
    Executes semantic similarity search over the knowledge base with role-filtered context.
    """
    vector_store = KnowledgeVectorStore.get_instance()
    # Enforce role from authenticated user token
    results = vector_store.search(query=payload.query, role=current_user["role"], top_k=payload.top_k)

    return {
        "query": payload.query,
        "role_applied": current_user["role"],
        "total_results": len(results),
        "results": results
    }

@router.get("/documents", response_model=Dict[str, Any])
async def list_documents(current_user: Dict[str, Any] = Depends(get_current_user)):
    """
    Returns list of all official utility documents and ingestion status.
    """
    vector_store = KnowledgeVectorStore.get_instance()
    doc_map: Dict[str, Dict[str, Any]] = {}

    for c in vector_store.chunks:
        # Hide internal documents from customers
        if current_user["role"] == UserRole.CUSTOMER.value and c["scope"] == "internal":
            continue

        doc_id = c["document_id"]
        if doc_id not in doc_map:
            doc_map[doc_id] = {
                "document_id": doc_id,
                "title": c["document_name"],
                "scope": c["scope"],
                "utility": c["utility"],
                "version": c.get("version", "2026.1"),
                "chunk_count": 0,
                "pages": set()
            }
        doc_map[doc_id]["chunk_count"] += 1
        doc_map[doc_id]["pages"].add(c["page_number"])

    docs = []
    for d in doc_map.values():
        docs.append({
            "document_id": d["document_id"],
            "title": d["title"],
            "scope": d["scope"],
            "utility": d["utility"],
            "version": d["version"],
            "chunk_count": d["chunk_count"],
            "page_count": len(d["pages"])
        })

    return {
        "total_documents": len(docs),
        "total_vector_chunks": len(vector_store.chunks),
        "documents": docs
    }

@router.delete("/documents/{document_id}", response_model=Dict[str, Any])
async def delete_document(
    document_id: str,
    current_user: Dict[str, Any] = Depends(require_role([UserRole.ADMINISTRATOR]))
):
    """
    Deletes an uploaded document from the vector store and database.
    """
    vector_store = KnowledgeVectorStore.get_instance()
    vector_store.delete_document(document_id)
    return {"success": True, "message": f"Document '{document_id}' removed from knowledge base."}
