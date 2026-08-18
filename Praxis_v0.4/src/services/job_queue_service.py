"""
Job Queue Service - Phase 3

Implements asynchronous task execution using Celery + Redis.
This allows Praxis to handle long-running tasks without blocking
the API, and to scale horizontally if needed.

For local development without Redis, falls back to synchronous
execution (Phase 2 behavior).
"""

import os
import json
import logging
from typing import Dict, List, Optional, Any
from datetime import datetime
from enum import Enum

logger = logging.getLogger(__name__)


class JobStatus(Enum):
    QUEUED = "queued"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class JobQueueService:
    """
    Asynchronous job queue using Celery + Redis.
    
    Features:
    - Queue tasks for background execution
    - Track job status and progress
    - Retry failed jobs
    - Result storage
    
    Fallback: If Redis is not available, executes synchronously.
    """
    
    def __init__(self, redis_url: Optional[str] = None):
        self.redis_url = redis_url or os.getenv("REDIS_URL", "redis://localhost:6379/0")
        self._celery_app = None
        self._use_celery = False
        
        # Try to initialize Celery
        try:
            self._init_celery()
            self._use_celery = True
            logger.info("Celery initialized successfully")
        except Exception as e:
            logger.warning(f"Celery initialization failed ({e}). Using synchronous fallback.")
            self._use_celery = False
    
    def _init_celery(self):
        """Initialize Celery application."""
        from celery import Celery
        
        # Test Redis connection first
        import redis
        r = redis.Redis.from_url(self.redis_url)
        try:
            r.ping()
        except Exception as e:
            raise ConnectionError(f"Redis not available: {e}")
        
        self._celery_app = Celery(
            'praxis',
            broker=self.redis_url,
            backend=self.redis_url,
        )
        
        # Configure Celery
        self._celery_app.conf.update(
            task_serializer='json',
            accept_content=['json'],
            result_serializer='json',
            timezone='UTC',
            enable_utc=True,
            task_track_started=True,
            task_time_limit=3600,  # 1 hour max
            task_soft_time_limit=3000,
        )
    
    def submit_job(
        self,
        task_type: str,
        payload: Dict[str, Any],
        priority: int = 5,
    ) -> Dict[str, str]:
        """
        Submit a job to the queue.
        
        Args:
            task_type: Type of task (execute_plan, generate_report, etc.)
            payload: Task-specific data
            priority: Job priority (1=highest, 10=lowest)
        
        Returns:
            Dict with job_id and status
        """
        if not self._use_celery:
            # Synchronous fallback
            logger.info(f"Executing {task_type} synchronously (Celery not available)")
            result = self._execute_sync(task_type, payload)
            return {
                "job_id": f"sync-{datetime.now().isoformat()}",
                "status": JobStatus.COMPLETED.value if result.get("success") else JobStatus.FAILED.value,
                "result": result,
            }
        
        # Queue with Celery
        task = self._get_celery_task(task_type)
        async_result = task.apply_async(
            args=[payload],
            priority=priority,
        )
        
        logger.info(f"Job {async_result.id} queued for {task_type}")
        
        return {
            "job_id": async_result.id,
            "status": JobStatus.QUEUED.value,
            "queue_position": priority,
        }
    
    def _get_celery_task(self, task_type: str):
        """Get the Celery task function for a given type."""
        # Import tasks module to register tasks
        from . import celery_tasks
        
        task_map = {
            "execute_plan": celery_tasks.execute_plan_task,
            "generate_report": celery_tasks.generate_report_task,
            "run_analysis": celery_tasks.run_analysis_task,
        }
        
        return task_map.get(task_type, celery_tasks.execute_plan_task)
    
    def _execute_sync(self, task_type: str, payload: Dict) -> Dict[str, Any]:
        """Execute task synchronously (fallback)."""
        from . import celery_tasks
        
        task_map = {
            "execute_plan": celery_tasks.execute_plan_task,
            "generate_report": celery_tasks.generate_report_task,
            "run_analysis": celery_tasks.run_analysis_task,
        }
        
        task = task_map.get(task_type, celery_tasks.execute_plan_task)
        
        try:
            result = task(payload)
            return {"success": True, "result": result}
        except Exception as e:
            logger.error(f"Synchronous execution failed: {e}")
            return {"success": False, "error": str(e)}
    
    def get_job_status(self, job_id: str) -> Dict[str, Any]:
        """Get the status of a job."""
        if not self._use_celery:
            return {
                "job_id": job_id,
                "status": "unknown",
                "message": "Celery not available",
            }
        
        from celery.result import AsyncResult
        
        result = AsyncResult(job_id, app=self._celery_app)
        
        return {
            "job_id": job_id,
            "status": result.status.lower(),
            "ready": result.ready(),
            "successful": result.successful() if result.ready() else None,
            "result": result.result if result.ready() else None,
        }
    
    def cancel_job(self, job_id: str) -> bool:
        """Cancel a running job."""
        if not self._use_celery:
            return False
        
        from celery.result import AsyncResult
        
        result = AsyncResult(job_id, app=self._celery_app)
        return result.revoke(terminate=True)
    
    def list_jobs(self, limit: int = 50) -> List[Dict[str, Any]]:
        """List recent jobs (requires additional infrastructure)."""
        # This would need Redis inspection or a result backend query
        # For now, return empty list
        return []


# ============================================================================
# CELERY TASKS
# ============================================================================

def make_celery_app(redis_url: str) -> 'Celery':
    """Create and configure Celery app for task registration."""
    from celery import Celery
    
    app = Celery(
        'praxis',
        broker=redis_url,
        backend=redis_url,
    )
    
    app.conf.update(
        task_serializer='json',
        accept_content=['json'],
        result_serializer='json',
        timezone='UTC',
        enable_utc=True,
        task_track_started=True,
        task_time_limit=3600,
        task_soft_time_limit=3000,
    )
    
    return app


# Create Celery app instance for task decoration
_celery_app = None

def get_celery_app():
    global _celery_app
    if _celery_app is None:
        redis_url = os.getenv("REDIS_URL", "redis://localhost:6379/0")
        _celery_app = make_celery_app(redis_url)
    return _celery_app


def execute_plan_task(payload: Dict[str, Any]) -> Dict[str, Any]:
    """
    Celery task: Execute a plan asynchronously.
    
    Payload expected keys:
    - task_id: ID of the task to execute
    - plan_id: ID of the validated plan
    - db_url: Database URL for session creation
    """
    import logging
    logging.basicConfig(level=logging.INFO)
    logger = logging.getLogger(__name__)
    
    logger.info(f"Starting plan execution for task {payload.get('task_id')}")
    
    try:
        # Import here to avoid circular imports
        from sqlalchemy import create_engine
        from sqlalchemy.orm import sessionmaker
        
        from ..models import Task, Plan
        from ..services.execution_engine import ExecutionEngine
        
        # Create DB session
        engine = create_engine(payload.get("db_url", "sqlite:///./praxis.db"))
        SessionLocal = sessionmaker(bind=engine)
        db = SessionLocal()
        
        # Get task and plan
        task = db.query(Task).filter(Task.id == payload["task_id"]).first()
        if not task:
            raise ValueError(f"Task {payload['task_id']} not found")
        
        plan = db.query(Plan).filter(Plan.id == payload.get("plan_id")).first()
        if not plan:
            raise ValueError(f"Plan {payload.get('plan_id')} not found")
        
        # Execute
        engine_service = ExecutionEngine(db)
        result = engine_service.execute_plan(plan, task)
        
        db.close()
        
        logger.info(f"Plan execution completed: {result.status}")
        
        return {
            "status": result.status,
            "task_id": task.id,
            "summary": result.summary if hasattr(result, "summary") else "Execution completed",
        }
        
    except Exception as e:
        logger.error(f"Plan execution failed: {e}")
        return {
            "status": "failed",
            "error": str(e),
        }


def generate_report_task(payload: Dict[str, Any]) -> Dict[str, Any]:
    """
    Celery task: Generate a report document.
    
    Payload expected keys:
    - task_id: ID of the task
    - template: Report template to use
    - data: Data to include in report
    """
    logger.info(f"Starting report generation for task {payload.get('task_id')}")
    
    try:
        # Import agents
        from ..agents import DocumentAgent
        
        agent = DocumentAgent()
        result = agent.execute({
            "task_id": payload.get("task_id"),
            "title": payload.get("title", "Rapport"),
            "work_dir": payload.get("work_dir", "./storage/artifacts"),
            "previous_outputs": payload.get("previous_outputs", {}),
        })
        
        return {
            "status": result["status"],
            "summary": result.get("summary", ""),
            "artifacts": result.get("artifacts", []),
        }
        
    except Exception as e:
        logger.error(f"Report generation failed: {e}")
        return {
            "status": "failed",
            "error": str(e),
        }


def run_analysis_task(payload: Dict[str, Any]) -> Dict[str, Any]:
    """
    Celery task: Run data analysis.
    
    Payload expected keys:
    - task_id: ID of the task
    - data_source: Path to data file
    - strategy: Cleaning strategy (A or B)
    """
    logger.info(f"Starting analysis for task {payload.get('task_id')}")
    
    try:
        from ..agents import DataAnalysisAgent
        
        agent = DataAnalysisAgent()
        result = agent.execute({
            "task_id": payload.get("task_id"),
            "data_sources": [{"path": payload.get("data_source")}],
            "strategy": payload.get("strategy", "B"),
            "work_dir": payload.get("work_dir", "./storage/artifacts"),
        })
        
        return {
            "status": result["status"],
            "summary": result.get("summary", ""),
            "artifacts": result.get("artifacts", []),
        }
        
    except Exception as e:
        logger.error(f"Analysis failed: {e}")
        return {
            "status": "failed",
            "error": str(e),
        }
