"""
Knowledge Base Service - Phase 3

Implements the vectorized Knowledge Base from §3.6 and §6.3:
- Store domain knowledge with embeddings (pgvector + sentence-transformers)
- Semantic search via RAG (Retrieval Augmented Generation)
- Used by ResearchAgent to find relevant methods, norms, templates

For MVP/SQLite fallback: uses FAISS (in-memory index) instead of pgvector.
PostgreSQL + pgvector is recommended for production.
"""

import os
import json
from typing import Dict, List, Optional, Any, Tuple
from datetime import datetime
from sqlalchemy.orm import Session
from sqlalchemy import text

from ..models import KnowledgeBase, KBContentType, KBConfidence, Source


class KnowledgeBaseService:
    """
    Vectorized Knowledge Base with semantic search.
    
    Supports two backends:
    - PostgreSQL + pgvector (production)
    - SQLite + FAISS (MVP/local development)
    """
    
    def __init__(self, db_session: Session):
        self.db = db_session
        self._use_pgvector = self._check_pgvector_available()
        
        if not self._use_pgvector:
            self._faiss_index = None
            self._embedding_cache: Dict[str, List[float]] = {}
            self._doc_store: Dict[str, Dict] = {}
            self._init_faiss()
    
    def _check_pgvector_available(self) -> bool:
        """Check if pgvector extension is available in the database."""
        if not self.db or "postgresql" not in str(self.db.bind.url):
            return False
        try:
            self.db.execute(text("SELECT 1 FROM pg_extension WHERE extname = 'vector'"))
            return True
        except Exception:
            return False
    
    def _init_faiss(self):
        """Initialize FAISS index for local/SQLite mode."""
        try:
            import faiss
            from sentence_transformers import SentenceTransformer
            
            self._embedding_model = SentenceTransformer('all-MiniLM-L6-v2')
            self._faiss_index = faiss.IndexFlatIP(384)  # inner product (cosine after normalize)
            self._index_map: List[str] = []  # maps index position -> doc_id
        except ImportError:
            self._faiss_index = None
            self._embedding_model = None
    
    def _get_embedding(self, text: str) -> List[float]:
        """Get embedding vector for text."""
        if self._use_pgvector or self._embedding_model is None:
            # Placeholder - will be computed by pgvector on DB side
            return []
        
        import numpy as np
        embedding = self._embedding_model.encode(text, normalize_embeddings=True)
        return embedding.astype('float32').tolist()
    
    def add_document(
        self,
        domain: str,
        title: str,
        content: str,
        content_type: KBContentType,
        source_ref: Optional[str] = None,
        tags: Optional[List[str]] = None,
        confidence: KBConfidence = KBConfidence.EXPLORATORY,
        summary: Optional[str] = None,
    ) -> KnowledgeBase:
        """
        Add a document to the Knowledge Base with its embedding.
        
        Args:
            domain: Subject area (e.g., "méthodes d'enquête", "cadre logique")
            title: Document title
            content: Full text content
            content_type: Type (method/norm/template/reference/course/article)
            source_ref: Reference to original source
            tags: Optional tags for filtering
            confidence: Validation status
            summary: Optional auto-generated or manual summary
        
        Returns:
            The created KnowledgeBase record
        """
        # Generate summary if not provided
        if not summary and len(content) > 500:
            summary = content[:500] + "..."
        elif not summary:
            summary = content
        
        kb_doc = KnowledgeBase(
            domain=domain,
            title=title,
            content_type=content_type,
            source_ref=source_ref,
            content_ref=None,  # Will store inline for small docs
            confidence=confidence,
            tags=tags or [],
            content=content,
            summary=summary,
        )
        
        self.db.add(kb_doc)
        self.db.commit()
        self.db.refresh(kb_doc)
        
        # Add to vector index
        if not self._use_pgvector and self._faiss_index is not None:
            embedding = self._get_embedding(f"{title} {content}")
            if embedding:
                import numpy as np
                self._faiss_index.add(np.array([embedding], dtype='float32'))
                self._index_map.append(kb_doc.id)
                self._doc_store[kb_doc.id] = {
                    "title": title,
                    "content": content,
                    "summary": summary,
                    "domain": domain,
                    "tags": tags or [],
                }
        
        return kb_doc
    
    def search(
        self,
        query: str,
        domain: Optional[str] = None,
        content_types: Optional[List[KBContentType]] = None,
        top_k: int = 5,
        min_confidence: KBConfidence = KBConfidence.EXPLORATORY,
    ) -> List[Dict[str, Any]]:
        """
        Search the Knowledge Base semantically.
        
        Args:
            query: Search query (natural language)
            domain: Optional filter by domain
            content_types: Optional filter by content type
            top_k: Number of results to return
            min_confidence: Minimum confidence level
        
        Returns:
            List of results with relevance scores and metadata
        """
        if self._use_pgvector:
            return self._search_pgvector(query, domain, content_types, top_k, min_confidence)
        else:
            return self._search_faiss(query, domain, content_types, top_k, min_confidence)
    
    def _search_pgvector(
        self,
        query: str,
        domain: Optional[str],
        content_types: Optional[List[KBContentType]],
        top_k: int,
        min_confidence: KBConfidence,
    ) -> List[Dict[str, Any]]:
        """Search using pgvector similarity."""
        from pgvector.sqlalchemy import Embedding
        
        # Build query with filters
        filters = []
        if domain:
            filters.append(KnowledgeBase.domain == domain)
        if content_types:
            filters.append(KnowledgeBase.content_type.in_(content_types))
        filters.append(KnowledgeBase.confidence.in_([min_confidence, KBConfidence.VALIDATED]))
        
        # Use pgvector's cosine similarity
        query_embedding = self._get_embedding(query)
        if not query_embedding:
            # Fallback to keyword search if no embedding model
            return self._keyword_search(domain, content_types, query, top_k)
        
        # Note: This requires pgvector column setup on the model
        # For now, fall back to keyword search if pgvector isn't fully configured
        return self._keyword_search(domain, content_types, query, top_k)
    
    def _search_faiss(
        self,
        query: str,
        domain: Optional[str],
        content_types: Optional[List[KBContentType]],
        top_k: int,
        min_confidence: KBConfidence,
    ) -> List[Dict[str, Any]]:
        """Search using FAISS similarity."""
        if self._faiss_index is None or self._embedding_model is None:
            return self._keyword_search(domain, content_types, query, top_k)
        
        import numpy as np
        
        query_embedding = self._get_embedding(query)
        if not query_embedding or self._faiss_index.ntotal == 0:
            return self._keyword_search(domain, content_types, query, top_k)
        
        # Search
        D, I = self._faiss_index.search(
            np.array([query_embedding], dtype='float32'),
            min(top_k * 2, self._faiss_index.ntotal)  # Get extra for filtering
        )
        
        results = []
        for i, idx in enumerate(I[0]):
            if idx >= len(self._index_map):
                continue
            
            doc_id = self._index_map[idx]
            doc = self._doc_store.get(doc_id, {})
            
            # Apply filters
            if domain and doc.get("domain") != domain:
                continue
            if content_types:
                # Would need to store content_type in doc_store
                pass
            
            results.append({
                "id": doc_id,
                "title": doc.get("title", ""),
                "content": doc.get("content", ""),
                "summary": doc.get("summary", ""),
                "domain": doc.get("domain", ""),
                "score": float(D[0][i]),
                "relevance": "high" if D[0][i] > 0.7 else "medium" if D[0][i] > 0.5 else "low",
            })
        
        return results[:top_k]
    
    def _keyword_search(
        self,
        domain: Optional[str],
        content_types: Optional[List[KBContentType]],
        query: str,
        top_k: int,
    ) -> List[Dict[str, Any]]:
        """Fallback keyword-based search."""
        filters = []
        if domain:
            filters.append(KnowledgeBase.domain == domain)
        if content_types:
            filters.append(KnowledgeBase.content_type.in_(content_types))
        
        query_terms = query.lower().split()
        
        candidates = self.db.query(KnowledgeBase).filter(*filters).all()
        
        scored = []
        for doc in candidates:
            score = 0
            text = f"{doc.title} {doc.summary or ''} {doc.content[:500]}".lower()
            for term in query_terms:
                if term in text:
                    score += 1
            
            if score > 0:
                scored.append({
                    "id": doc.id,
                    "title": doc.title,
                    "content": doc.content,
                    "summary": doc.summary,
                    "domain": doc.domain,
                    "content_type": doc.content_type.value,
                    "score": score,
                    "relevance": "high" if score >= 3 else "medium" if score >= 2 else "low",
                })
        
        scored.sort(key=lambda x: x["score"], reverse=True)
        return scored[:top_k]
    
    def get_by_id(self, doc_id: str) -> Optional[KnowledgeBase]:
        """Get a specific document by ID."""
        return self.db.query(KnowledgeBase).filter(KnowledgeBase.id == doc_id).first()
    
    def list_domains(self) -> List[str]:
        """List all domains in the Knowledge Base."""
        results = self.db.query(KnowledgeBase.domain).distinct().all()
        return [r[0] for r in results if r[0]]
    
    def delete_document(self, doc_id: str) -> bool:
        """Delete a document from the Knowledge Base."""
        doc = self.get_by_id(doc_id)
        if not doc:
            return False
        
        self.db.delete(doc)
        self.db.commit()
        
        # Remove from FAISS index (requires rebuild - simplified here)
        if doc_id in self._doc_store:
            del self._doc_store[doc_id]
            # Rebuild index without this doc
            self._rebuild_faiss_index()
        
        return True
    
    def _rebuild_faiss_index(self):
        """Rebuild FAISS index after deletion."""
        if self._faiss_index is None or self._embedding_model is None:
            return
        
        import faiss
        import numpy as np
        
        self._faiss_index = faiss.IndexFlatIP(384)
        self._index_map = []
        
        for doc_id, doc in self._doc_store.items():
            embedding = self._get_embedding(f"{doc['title']} {doc['content']}")
            if embedding:
                self._faiss_index.add(np.array([embedding], dtype='float32'))
                self._index_map.append(doc_id)
    
    def get_stats(self) -> Dict[str, Any]:
        """Get statistics about the knowledge base."""
        if self.db:
            try:
                total_docs = self.db.query(KnowledgeBase).count()
                domains = self.list_domains()
            except Exception:
                total_docs = len(self._doc_store)
                domains = list(set(d.get('domain', 'unknown') for d in self._doc_store.values()))
        else:
            total_docs = len(self._doc_store)
            domains = list(set(d.get('domain', 'unknown') for d in self._doc_store.values()))
        
        return {
            "total_documents": total_docs,
            "domains": domains,
            "backend": "pgvector" if self._use_pgvector else "faiss",
        }
    
    def seed_sample_data(self):
        """Seed the Knowledge Base with sample evaluation-related documents."""
        sample_docs = [
            {
                "domain": "méthodes d'enquête",
                "title": "Guide de l'échantillonnage en évaluation",
                "content": """
L'échantillonnage est une étape critique dans toute enquête d'évaluation. 
Il existe plusieurs méthodes : échantillonnage aléatoire simple, stratifié, 
en grappes, ou de commodité. Le choix dépend des ressources disponibles, 
de la taille de la population cible, et des objectifs de généralisation.

Pour les évaluations participatives, privilégier un échantillonnage purposif 
qui capture la diversité des perspectives. Pour les évaluations quantitatives, 
un échantillonnage probabiliste permet des inférences statistiques.

Taille d'échantillon recommandée : minimum 30 observations par sous-groupe 
pour des analyses descriptives fiables ; 100+ pour des analyses multivariées.
                """,
                "content_type": KBContentType.METHOD,
                "tags": ["échantillonnage", "enquête", "méthodologie"],
                "confidence": KBConfidence.VALIDATED,
            },
            {
                "domain": "cadre logique",
                "title": "Template de cadre logique standard",
                "content": """
Un cadre logique structure un projet en quatre niveaux :
1. Objectif global (impact à long terme)
2. Objectif spécifique (outcome)
3. Résultats (outputs)
4. Activités

Pour chaque niveau, spécifier :
- Indicateurs objectivement vérifiables (IOV)
- Sources de vérification
- Hypothises/risques

Exemple :
Objectif spécifique : Améliorer la sécurité alimentaire des ménages ruraux
Indicateur : % de ménages avec ≥ 3 repas/jour (baseline 45%, cible 70%)
Source : Enquête ménages baseline/endline
Hypothèse : Stabilité climatique et politique durant le projet
                """,
                "content_type": KBContentType.TEMPLATE,
                "tags": ["cadre logique", "planification", "template"],
                "confidence": KBConfidence.VALIDATED,
            },
            {
                "domain": "analyse de données",
                "title": "Stratégies de nettoyage de données d'enquête",
                "content": """
Deux stratégies principales pour traiter les anomalies :

Stratégie A (conservative) : Exclure toute ligne contenant une anomalie
- Avantage : Base finale entièrement fiable
- Inconvénient : Perte potentielle de données valides

Stratégie B (préservation) : Recoder les valeurs anomales en NA
- Avantage : Préserve la taille d'échantillon
- Inconvénient : Réduit la puissance statistique sur certaines variables

Recommandation : Utiliser Stratégie B par défaut, sauf si >20% des lignes 
sont touchées, auquel cas reconsidérer la qualité globale des données.

Toujours documenter : nombre d'anomalies, types, actions prises.
                """,
                "content_type": KBContentType.METHOD,
                "tags": ["nettoyage", "données", "qualité"],
                "confidence": KBConfidence.VALIDATED,
            },
        ]
        
        for doc in sample_docs:
            existing = self.db.query(KnowledgeBase).filter(
                KnowledgeBase.title == doc["title"]
            ).first()
            if not existing:
                self.add_document(
                    domain=doc["domain"],
                    title=doc["title"],
                    content=doc["content"].strip(),
                    content_type=doc["content_type"],
                    tags=doc["tags"],
                    confidence=doc["confidence"],
                )


# ============================================================================
# RESEARCH AGENT - Updated with RAG capability
# ============================================================================

class ResearchAgentWithRAG:
    """
    §9 - Research Agent with RAG (Phase 3 implementation)
    
    Uses the KnowledgeBaseService to find relevant information
    and cite proper sources (§3.13 - Sources & Evidence).
    """
    
    name = "ResearchAgent"
    description = "Searches Knowledge Base and synthesizes findings with citations"
    
    def __init__(self, db_session: Session):
        self.db = db_session
        self.kb_service = KnowledgeBaseService(db_session)
    
    def execute(self, context: Dict[str, Any]) -> Dict[str, Any]:
        """
        Execute research using RAG.
        
        Context expected keys:
        - research_query: str (the question/topic to research)
        - domain: Optional[str] (filter by domain)
        - work_dir: str (where to write outputs)
        """
        import os
        import json
        
        query = context.get("research_query") or context.get("raw_request", "")
        domain = context.get("domain")
        work_dir = context.get("work_dir", ".")
        
        if not query:
            return {
                "status": "failed",
                "error": "no_query",
                "summary": "Aucune question de recherche n'a été fournie.",
            }
        
        # Search Knowledge Base
        results = self.kb_service.search(
            query=query,
            domain=domain,
            top_k=5,
        )
        
        if not results:
            return {
                "status": "success",
                "summary": f"Aucun résultat trouvé dans la Knowledge Base pour : '{query}'. "
                          "Considérer enrichir la base avec des documents de domaine.",
                "artifacts": [],
            }
        
        # Synthesize findings
        synthesis = self._synthesize(results, query)
        
        # Write output
        os.makedirs(work_dir, exist_ok=True)
        output_path = os.path.join(work_dir, "research_findings.json")
        with open(output_path, "w", encoding="utf-8") as f:
            json.dump({
                "query": query,
                "synthesis": synthesis,
                "sources": [
                    {
                        "id": r["id"],
                        "title": r["title"],
                        "domain": r["domain"],
                        "relevance": r["relevance"],
                    }
                    for r in results
                ],
            }, f, ensure_ascii=False, indent=2)
        
        return {
            "status": "success",
            "summary": f"Recherche terminée : {len(results)} sources pertinentes trouvées.",
            "artifacts": [
                {
                    "role": "research_findings",
                    "kind": "analysis",
                    "format": "json",
                    "file_path": output_path,
                    "metadata": {
                        "n_sources": len(results),
                        "query": query,
                    },
                }
            ],
        }
    
    def _synthesize(self, results: List[Dict], query: str) -> str:
        """Synthesize findings from search results."""
        # MVP: Simple concatenation with source attribution
        # Future: LLM-based synthesis with proper citation formatting
        
        parts = []
        for r in results:
            parts.append(
                f"\n--- {r['title']} ({r['domain']}) ---\n"
                f"{r['summary'] or r['content'][:300]}...\n"
                f"[Pertinence: {r['relevance']}]"
            )
        
        return f"Résultats de recherche pour '{query}':\n\n" + "\n".join(parts)
    
    def get_capabilities(self) -> List[str]:
        return [
            "semantic_search",
            "knowledge_retrieval",
            "source_citation",
            "synthesis",
        ]
