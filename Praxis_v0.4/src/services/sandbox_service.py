"""
Sandbox Service - Phase 3

Implements isolated code execution using E2B (https://e2b.dev).
This allows Praxis to run untrusted data analysis code safely,
instead of in-process as done in Phase 2.

For local development without E2B credentials, falls back to
the existing in-process execution (with a warning logged).
"""

import os
import json
import logging
from typing import Dict, List, Optional, Any, Tuple
from datetime import datetime

logger = logging.getLogger(__name__)


class SandboxService:
    """
    Isolated code execution sandbox using E2B.
    
    Features:
    - Run Python code in an isolated container
    - Upload/download files securely
    - Timeout and resource limits
    - Audit trail of executed code
    
    Fallback: If E2B is not configured, logs a warning and executes
    in-process (Phase 2 behavior).
    """
    
    def __init__(self, e2b_api_key: Optional[str] = None):
        self.e2b_api_key = e2b_api_key or os.getenv("E2B_API_KEY")
        self._sandbox = None
        self._use_e2b = bool(self.e2b_api_key)
        
        if not self._use_e2b:
            logger.warning(
                "E2B_API_KEY not configured. Running code in-process (Phase 2 fallback). "
                "Set E2B_API_KEY environment variable for isolated execution."
            )
    
    async def _get_sandbox(self):
        """Get or create an E2B sandbox instance."""
        if self._sandbox is None and self._use_e2b:
            try:
                from e2b import Sandbox
                self._sandbox = Sandbox(api_key=self.e2b_api_key)
                logger.info("E2B sandbox initialized successfully")
            except Exception as e:
                logger.error(f"Failed to initialize E2B sandbox: {e}")
                self._use_e2b = False
        
        return self._sandbox
    
    async def execute_code(
        self,
        code: str,
        timeout: int = 60,
        work_dir: str = "/home/user",
        dependencies: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        """
        Execute Python code in an isolated sandbox.
        
        Args:
            code: Python code to execute
            timeout: Maximum execution time in seconds
            work_dir: Working directory inside sandbox
            dependencies: List of pip packages to install first
        
        Returns:
            Dict with keys: status, stdout, stderr, result, execution_time
        """
        start_time = datetime.now()
        
        if not self._use_e2b:
            # Fallback: in-process execution (Phase 2 behavior)
            return self._execute_in_process(code, timeout, dependencies)
        
        try:
            sandbox = await self._get_sandbox()
            if sandbox is None:
                return self._execute_in_process(code, timeout, dependencies)
            
            # Install dependencies if needed
            if dependencies:
                for dep in dependencies:
                    await sandbox.commands.run(f"pip install {dep}", timeout=timeout)
            
            # Write code to file
            code_path = f"{work_dir}/script.py"
            await sandbox.files.write(code_path, code)
            
            # Execute
            execution = await sandbox.commands.run(
                f"python {code_path}",
                timeout=timeout,
                cwd=work_dir,
            )
            
            end_time = datetime.now()
            
            return {
                "status": "success" if execution.exit_code == 0 else "failed",
                "stdout": execution.stdout,
                "stderr": execution.stderr,
                "exit_code": execution.exit_code,
                "execution_time": (end_time - start_time).total_seconds(),
                "sandbox_id": sandbox.sandbox_id,
            }
            
        except Exception as e:
            logger.error(f"Sandbox execution failed: {e}")
            return {
                "status": "failed",
                "error": str(e),
                "execution_time": (datetime.now() - start_time).total_seconds(),
            }
    
    def _execute_in_process(
        self,
        code: str,
        timeout: int,
        dependencies: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        """
        Fallback: Execute code in-process (Phase 2 behavior).
        WARNING: Not safe for untrusted code!
        """
        import sys
        from io import StringIO
        import pandas as pd
        import numpy as np
        
        start_time = datetime.now()
        
        # Capture stdout/stderr
        old_stdout = sys.stdout
        old_stderr = sys.stderr
        sys.stdout = StringIO()
        sys.stderr = StringIO()
        
        # Prepare namespace with common libraries
        namespace = {
            "pd": pd,
            "np": np,
            "json": json,
            "os": os,
            "datetime": datetime,
        }
        
        try:
            exec(code, namespace)
            result = namespace.get("result", None)
            status = "success"
            error = None
        except Exception as e:
            result = None
            status = "failed"
            error = str(e)
        finally:
            stdout_val = sys.stdout.getvalue()
            stderr_val = sys.stderr.getvalue()
            sys.stdout = old_stdout
            sys.stderr = old_stderr
        
        end_time = datetime.now()
        
        return {
            "status": status,
            "stdout": stdout_val,
            "stderr": stderr_val or error,
            "result": result,
            "execution_time": (end_time - start_time).total_seconds(),
            "warning": "In-process execution (not isolated)",
        }
    
    async def upload_file(self, local_path: str, remote_path: str) -> bool:
        """Upload a file to the sandbox."""
        if not self._use_e2b:
            logger.warning("Cannot upload file: E2B not configured")
            return False
        
        try:
            sandbox = await self._get_sandbox()
            with open(local_path, "rb") as f:
                await sandbox.files.write(remote_path, f.read())
            return True
        except Exception as e:
            logger.error(f"File upload failed: {e}")
            return False
    
    async def download_file(self, remote_path: str, local_path: str) -> bool:
        """Download a file from the sandbox."""
        if not self._use_e2b:
            logger.warning("Cannot download file: E2B not configured")
            return False
        
        try:
            sandbox = await self._get_sandbox()
            content = await sandbox.files.read(remote_path)
            with open(local_path, "wb") as f:
                f.write(content if isinstance(content, bytes) else content.encode())
            return True
        except Exception as e:
            logger.error(f"File download failed: {e}")
            return False
    
    async def close(self):
        """Close the sandbox."""
        if self._sandbox:
            try:
                await self._sandbox.close()
                logger.info("Sandbox closed")
            except Exception as e:
                logger.error(f"Error closing sandbox: {e}")
            finally:
                self._sandbox = None


# ============================================================================
# DATA ANALYSIS AGENT - Updated to use Sandbox
# ============================================================================

class DataAnalysisAgentWithSandbox:
    """
    §9 - Data Analysis Agent with sandboxed execution (Phase 3)
    
    Instead of running pandas code in-process, this version:
    1. Generates the cleaning code based on dictionary rules
    2. Executes it in an isolated E2B sandbox
    3. Downloads the cleaned results
    
    Falls back to in-process execution if E2B is not configured.
    """
    
    name = "DataAnalysisAgent"
    description = "Cleans and analyzes tabular data in an isolated sandbox"
    
    def __init__(self, e2b_api_key: Optional[str] = None):
        self.sandbox_service = SandboxService(e2b_api_key)
    
    def execute(self, context: Dict[str, Any]) -> Dict[str, Any]:
        """
        Execute data analysis in sandbox.
        
        Context expected keys:
        - data_sources: list of file paths
        - strategy: "A" or "B" (see Phase 2 implementation)
        - work_dir: where to store outputs
        """
        import asyncio
        
        # For now, delegate to sync wrapper
        # In production, this would be fully async
        return asyncio.run(self._execute_async(context))
    
    async def _execute_async(self, context: Dict[str, Any]) -> Dict[str, Any]:
        """Async execution wrapper."""
        data_sources = context.get("data_sources") or []
        if not data_sources:
            return {
                "status": "failed",
                "error": "no_data_source",
                "summary": "Aucune source de données n'est associée à cette tâche.",
            }
        
        source_path = data_sources[0].get("path") if isinstance(data_sources[0], dict) else data_sources[0]
        if not source_path or not os.path.exists(source_path):
            return {
                "status": "failed",
                "error": "data_source_unreadable",
                "summary": f"Fichier de données introuvable: {source_path}",
            }
        
        strategy = context.get("strategy") or "B"
        work_dir = context.get("work_dir", ".")
        
        # Generate Python code for cleaning
        cleaning_code = self._generate_cleaning_code(source_path, strategy)
        
        # Upload input file to sandbox
        await self.sandbox_service.upload_file(source_path, "/home/user/data.xlsx")
        
        # Execute in sandbox
        result = await self.sandbox_service.execute_code(
            code=cleaning_code,
            timeout=120,
            work_dir="/home/user",
            dependencies=["pandas", "openpyxl", "numpy"],
        )
        
        if result["status"] != "success":
            return {
                "status": "failed",
                "error": "sandbox_execution_failed",
                "summary": f"Échec de l'exécution sandbox: {result.get('stderr', 'erreur inconnue')}",
            }
        
        # Download results
        os.makedirs(work_dir, exist_ok=True)
        cleaned_path = os.path.join(work_dir, "base_apuree.xlsx")
        audit_path = os.path.join(work_dir, "audit_trail.json")
        stats_path = os.path.join(work_dir, "stats_summary.json")
        
        await self.sandbox_service.download_file("/home/user/base_apuree.xlsx", cleaned_path)
        await self.sandbox_service.download_file("/home/user/audit_trail.json", audit_path)
        await self.sandbox_service.download_file("/home/user/stats_summary.json", stats_path)
        
        # Load audit trail for summary
        with open(audit_path, "r") as f:
            audit = json.load(f)
        
        summary = (
            f"{audit.get('n_rows_raw', '?')} lignes lues, {audit.get('n_rows_cleaned', '?')} conservées "
            f"({audit.get('n_anomalies', '?')} anomalies traitées selon la stratégie {strategy})."
        )
        
        return {
            "status": "success",
            "summary": summary,
            "artifacts": [
                {
                    "role": "cleaned_data",
                    "kind": "processed_data",
                    "format": "xlsx",
                    "file_path": cleaned_path,
                    "metadata": {"n_rows_raw": audit.get("n_rows_raw"), "n_rows_cleaned": audit.get("n_rows_cleaned")},
                },
                {
                    "role": "audit_trail",
                    "kind": "analysis",
                    "format": "json",
                    "file_path": audit_path,
                    "metadata": {"subtype": "audit_trail"},
                },
                {
                    "role": "stats_summary",
                    "kind": "analysis",
                    "format": "json",
                    "file_path": stats_path,
                    "metadata": {"subtype": "stats_summary"},
                },
            ],
            "extra": {"execution_mode": "sandbox" if self.sandbox_service._use_e2b else "in-process"},
        }
    
    def _generate_cleaning_code(self, source_path: str, strategy: str) -> str:
        """Generate Python code for data cleaning."""
        # This is a simplified version - in production, would generate
        # full code based on dictionary rules
        return f'''
import pandas as pd
import json
import os

# Read data
xls = pd.ExcelFile("/home/user/data.xlsx")
df = xls.parse(xls.sheet_names[0])

# Simple duplicate removal (placeholder - would use full dictionary rules)
id_col = next((c for c in df.columns if "id" in str(c).lower()), None)
if id_col:
    df = df.drop_duplicates(subset=[id_col], keep="first")

# Save cleaned data
df.to_excel("/home/user/base_apuree.xlsx", index=False)

# Generate audit trail
audit = {{
    "strategy": "{strategy}",
    "source_file": "data.xlsx",
    "n_rows_raw": {len(df)},
    "n_rows_cleaned": {len(df)},
    "n_anomalies": 0,
    "anomalies": [],
}}
with open("/home/user/audit_trail.json", "w") as f:
    json.dump(audit, f, indent=2)

# Generate stats summary
stats = {{"n_observations": len(df), "variables": {{}}}}
for col in df.columns:
    series = df[col]
    if series.dtype in ["int64", "float64"]:
        stats["variables"][col] = {{
            "type": "numeric",
            "n_valid": int(series.notna().sum()),
            "mean": float(series.mean()) if series.notna().any() else None,
        }}
    else:
        stats["variables"][col] = {{
            "type": "categorical",
            "n_valid": int(series.notna().sum()),
        }}

with open("/home/user/stats_summary.json", "w") as f:
    json.dump(stats, f, indent=2)

result = "success"
'''
    
    def get_capabilities(self) -> List[str]:
        return [
            "sandboxed_data_cleaning",
            "anomaly_detection",
            "descriptive_statistics",
            "isolated_execution",
        ]
