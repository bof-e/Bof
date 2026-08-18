# Refonte v0.4 — journal de décisions

Ce document explique ce qui a changé entre l'archive que tu m'as fournie (`PraxisFinal.zip`) et cette version, et pourquoi. Il est écrit pour toi et pour n'importe quel agent de code (Claude Code, Gemini, Qwen...) qui reprendrait ce projet ensuite.

## Diagnostic initial

L'archive contenait deux implémentations parallèles et déconnectées :

1. **Un "MVP Phase 1"** Next.js + Prisma + SQLite : un modèle `Task` générique (`status: "pending"`), sans aucun rapport avec le document de conception v0.3.
2. **Un backend FastAPI + SQLAlchemy**, nettement plus riche (770 lignes de modèles, 8 services avec une vraie logique métier — moteur de readiness pondéré, machine à états, recovery, provenance des artefacts) mais **entièrement déconnecté du premier**, et surtout : **rien n'exécutait jamais un plan**. Les agents (`DataAnalysisAgent`, `DocumentAgent`, etc.) étaient des stubs renvoyant des dictionnaires statiques. C'est exactement le trou identifié dans ta propre feuille de route (§11, Phase 2).

## Décisions structurelles

- **FastAPI + SQLAlchemy = seule source de vérité.** Suppression de Prisma, du schéma SQLite côté Node, et de la route `/api/tasks` Next.js qui l'utilisait. Le frontend Next.js devient un client API pur (aucun accès direct à une base de données).
- **Suppression de `PraxisBackup/`** : une sauvegarde d'un état antérieur, déjà intégrée dans `src/`.
- **Suppression de 6 fichiers de documentation redondants/contradictoires** (`README_DEPLOIEMENT*.md`, `README_FICHIERS.md`, `README_INTEGRATION.md`, `TESTER_LOCALEMENT.md`) au profit d'un seul `README.md`.
- **Suppression des workflows CI** (`.github/workflows/`) : ils pointaient vers une structure de dossiers (`praxis/`) différente de la racine réelle du dépôt et référençaient des secrets GCP/Vercel jamais configurés — ils auraient échoué au premier déclenchement. Prématuré pour un outil personnel à ce stade.
- **`docker-compose.yml` ne définissait pas de service frontend** alors que `docker/Dockerfile.frontend` existait — corrigé. Le service `redis` a été retiré (aucune file de jobs n'existe dans ce MVP ; la doc `settings.py` documentait déjà ce choix, `docker-compose.yml` ne le reflétait pas).

## La pièce manquante : `src/services/execution_engine.py`

C'est le vrai travail de cette refonte. Le moteur :
- fait tourner les étapes d'un `Plan` validé une par une, en dispatchant vers l'agent assigné par l'`Orchestrator` ;
- persiste les artefacts produits avec leur lignage (`derived_from`) via `ArtifactService` ;
- route les échecs vers `ErrorRecoveryService` (retry / ask_user / escalate selon le type d'erreur) ;
- **reprend une exécution interrompue** à l'étape qui a échoué plutôt que de tout rejouer (voir tests `test_missing_data_pauses_for_user_then_resumes`) ;
- refuse silencieusement de régénérer un livrable déjà produit sauf `force=True` (idempotence).

Les agents `DataAnalysisAgent`, `DocumentAgent` et `PresentationAgent` ont été réécrits avec du vrai code (pandas pour le nettoyage façon Stratégie B du cas pilote, `python-docx` et `python-pptx` pour les livrables). `ResearchAgent` reste un stub, mais un stub **honnête** : il annonce explicitement que la Knowledge Base/RAG n'existe pas encore (Phase 3), plutôt que de fabriquer de fausses sources.

## Point d'originalité : l'explorateur de traçabilité

Le document de conception justifie tout le système de provenance (§6.2) par un exemple concret : *"si le superviseur demande 'pourquoi le ménage MEN_035 a disparu des moyennes ?', Praxis remonte le graphe."* Ce mécanisme n'était jamais implémenté — le graphe existait sur le papier.

`ArtifactService.explain_row(task_id, row_id)` (endpoint `GET /tasks/{id}/traceability?row_id=...`) répond exactement à cette question : il retrouve le journal d'anomalies le plus récent, cherche l'identifiant, et renvoie la variable, la raison et l'action appliquée. Câblé côté frontend dans un vrai encart "Explorateur de traçabilité" sur la page de détail d'une tâche.

## Bugs silencieux corrigés en cours de route

Aucun n'avait de test avant cette refonte — ils ne se déclenchaient qu'à l'exécution réelle, ce que le code n'avait jamais fait avant.

1. **`readiness_engine.py`** — `DEFAULT_MODELS.get(task_type, DEFAULT_MODELS[TaskType.AUTRE])` plantait pour *toute* tâche : Python évalue la valeur par défaut avant l'appel à `.get()`, et `TaskType.AUTRE` n'avait pas d'entrée dans le dictionnaire. Corrigé en ajoutant l'entrée manquante.
2. **`orchestrator.decide_recovery_strategy`** — comparait un membre d'`Enum` brut à des chaînes de caractères (`error_type == "technical"`), toujours faux pour un `Enum` non-`str`. Toutes les erreurs tombaient silencieusement dans la branche par défaut. Corrigé en comparant `.value`.
3. **`artifact_service.create_artifact`** — construisait `Artifact(metadata=...)`, mais la colonne réelle s'appelle `extra_metadata` (SQLAlchemy réserve `metadata` comme attribut de classe). L'affectation ne levait aucune erreur ; elle écrivait dans un attribut Python fantôme, jamais persisté. Toutes les métadonnées d'artefacts étaient perdues silencieusement depuis le début.
4. **`database.py`** — chaque requête FastAPI ouvrait une session SQLAlchemy jamais fermée (fuite de connexion). Remplacé par une factory de session unique + une dépendance génératrice qui ferme systématiquement la session.
5. **`next.config.mjs`** ne déclarait pas `output: 'standalone'`, et `docker/Dockerfile.frontend` copiait un dossier `public/` qui n'existait pas — le build Docker du frontend aurait échoué. `Dockerfile.frontend` référençait aussi Prisma (`npx prisma generate`), supprimé avec le reste de la stack Prisma.
6. **`docker/Dockerfile.backend`** lance `gunicorn` en production mais `gunicorn` n'était pas dans `requirements.txt` — ajouté.

## Ce qui reste ouvert (Phase 3, documenté honnêtement, pas simulé)

- Knowledge Base vectorisée (pgvector/RAG) — `ResearchAgent` reste un stub qui le dit.
- Sandbox d'exécution isolée (E2B) — tout tourne in-process aujourd'hui ; acceptable pour un outil strictement personnel, à revoir si des données tierces sensibles y transitent un jour.
- Reformulation/planification par un vrai LLM — `UnderstandingAgent`/`PlanningAgent` restent des heuristiques déterministes.
- File de jobs asynchrone — exécution synchrone assumée pour cette taille de MVP.
