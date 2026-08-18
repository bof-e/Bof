# Praxis v0.4

Atelier de travail intelligent personnel — voir [`docs/PRAXIS_CONCEPTION_v0.3.md`](docs/PRAXIS_CONCEPTION_v0.3.md) pour la vision et l'architecture complète, et [`docs/REFONTE_v0.4.md`](docs/REFONTE_v0.4.md) pour ce qui a changé dans cette refonte.

Stack : **FastAPI + SQLAlchemy** (backend, seule source de vérité) + **Next.js** (frontend, client API pur, sans accès direct à la base).

## Démarrage rapide (sans Docker)

### Backend

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
uvicorn src.api.main:app --reload --port 8000
```

Par défaut, le backend utilise SQLite (`praxis.db`, créé automatiquement au premier démarrage). Aucune configuration requise. Pour Postgres, voir `.env.example`.

### Frontend

```bash
npm install
NEXT_PUBLIC_API_URL=http://localhost:8000 npm run dev
```

Ouvrir http://localhost:3000.

> ⚠️ `NEXT_PUBLIC_API_URL` est figé **au build**, pas lu au runtime (limitation de Next.js). Si vous changez l'URL du backend, relancez `npm run build`.

## Avec Docker

```bash
docker compose up --build
```

Lance Postgres + backend (port 8000) + frontend (port 3000).

## Tests

```bash
pip install -r requirements.txt
pytest
```

La suite (`tests/`) couvre le pipeline complet du cas pilote (§8 du document de conception) de bout en bout : création de tâche → readiness → plan → exécution réelle (nettoyage pandas, génération docx/pptx) → traçabilité, ainsi que trois régressions de bugs trouvés en cours de route (voir `docs/REFONTE_v0.4.md`).

## Structure du projet

```
src/
  api/main.py           # Endpoints FastAPI - la seule interface HTTP
  models/                # Modèles SQLAlchemy (Task, Plan, Execution, Artifact, ...)
  services/
    orchestrator.py      # Machine à états, assignation agent↔étape, stratégie de recovery
    execution_engine.py  # Fait tourner un Plan validé à travers les agents (le cœur du Phase 2)
    readiness_engine.py  # Score de préparation multidimensionnel par type de tâche
    error_recovery.py    # Journal d'erreurs + stratégies (retry/ask_user/escalate)
    validation_service.py# Contrôle qualité automatique avant livraison
    artifact_service.py  # Stockage des artefacts + provenance/lineage + traçabilité
    task_service.py / project_service.py / learning_service.py
  agents/                 # Un agent par type d'étape (nettoyage, rédaction, présentation...)
  config/settings.py
src/app/                  # Pages Next.js (App Router)
src/components/
src/lib/api.ts             # Client API TypeScript - point d'entrée unique vers le backend
tests/
docker/
docs/
```

## Ce qui fonctionne aujourd'hui (Phase 2 du roadmap, §11)

- Créer une tâche, uploader un fichier de données, évaluer sa préparation (readiness), générer et valider un plan.
- Exécuter le plan pour de vrai : l'agent de données lit un classeur Excel (feuille de données + dictionnaire de variables optionnel + notes de terrain optionnelles), détecte doublons et valeurs hors bornes/liste, applique la stratégie de nettoyage B (recodage en valeur manquante par défaut, stratégie A disponible), et produit une base apurée + un journal d'anomalies.
- Génération réelle d'un rapport `.docx` et d'une présentation `.pptx` à partir de ces résultats.
- Reprise sur erreur : si une étape échoue (ex. fichier de données manquant), la tâche passe en `error_recovery` ; une fois corrigée, ré-appeler `/execute` reprend à l'étape qui a échoué plutôt que de tout refaire.
- Explorateur de traçabilité : `GET /tasks/{id}/traceability?row_id=...` répond à "pourquoi cette observation a-t-elle disparu ou changé ?" en remontant jusqu'au journal d'anomalies — implémente concrètement l'exemple du §6.2 du document de conception.

## Phase 3 — Implémentée (avec fallbacks pour développement local)

Les fonctionnalités Phase 3 suivantes sont maintenant implémentées :

### 1. Knowledge Base vectorisée (RAG)
- **Service** : `src/services/knowledge_base_service.py`
- **Fonctionnalités** :
  - Stockage de documents avec embeddings (sentence-transformers)
  - Recherche sémantique via FAISS (SQLite) ou pgvector (PostgreSQL)
  - `ResearchAgentWithRAG` pour recherche documentaire avec citations
  - Données d'exemple incluses (méthodes d'enquête, cadre logique, nettoyage)
- **Configuration** : Aucun setup requis — FAISS fonctionne immédiatement. Pour pgvector : utiliser PostgreSQL avec l'extension `vector`.

### 2. Sandbox d'exécution isolée (E2B)
- **Service** : `src/services/sandbox_service.py`
- **Fonctionnalités** :
  - Exécution de code Python dans un container isolé
  - Upload/download de fichiers sécurisé
  - Timeout et limites de ressources
  - Fallback automatique vers l'exécution in-process si E2B non configuré
- **Configuration** : Définir `E2B_API_KEY` pour l'exécution isolée. Sans clé, utilise le mode Phase 2 (in-process).

### 3. Intégration LLM (OpenAI / Anthropic)
- **Service** : `src/services/llm_service.py`
- **Fonctionnalités** :
  - `UnderstandingAgentWithLLM` : reformulation et questions de clarification contextuelles
  - `PlanningAgentWithLLM` : génération de plans adaptatifs par type de tâche
  - Support multi-provider (OpenAI GPT-4, Anthropic Claude)
  - Fallback heuristique si aucune clé API configurée
- **Configuration** : Définir `OPENAI_API_KEY` ou `ANTHROPIC_API_KEY`. Auto-détection du provider disponible.

### 4. File de jobs asynchrone (Celery/Redis)
- **Service** : `src/services/job_queue_service.py`
- **Fonctionnalités** :
  - Submission de tâches en arrière-plan
  - Suivi du statut des jobs
  - Retry et gestion d'échec
  - Fallback synchrone si Redis indisponible
- **Configuration** : Définir `REDIS_URL` (défaut: `redis://localhost:6379/0`). Sans Redis, exécution synchrone.

### Notes d'utilisation

Tous les services Phase 3 sont conçus avec une **dégradation gracieuse** :
- Ils fonctionnent immédiatement en local sans configuration supplémentaire
- Les fonctionnalités avancées s'activent automatiquement quand les credentials sont présents
- Le code existant Phase 2 continue de fonctionner sans modification

Pour activer toutes les fonctionnalités Phase 3, créer un `.env` :
```bash
# LLM (choisir un provider)
OPENAI_API_KEY=sk-...
# ou
ANTHROPIC_API_KEY=sk-ant-...

# Sandbox isolée
E2B_API_KEY=...

# File de jobs async
REDIS_URL=redis://localhost:6379/0

# Provider préféré (optionnel, auto-détecté sinon)
LLM_PROVIDER=openai  # ou anthropic, ou auto
```
