"""
LLM Service - Phase 3

Provides LLM integration for Understanding and Planning agents.
Supports multiple providers (OpenAI, Anthropic) with fallback.

This replaces the deterministic heuristics in Phase 2 with
actual language model calls for:
- Request reformulation and understanding
- Plan generation
- Clarification question formulation
"""

import os
import json
import logging
from typing import Dict, List, Optional, Any
from abc import ABC, abstractmethod

logger = logging.getLogger(__name__)


class LLMProvider(ABC):
    """Abstract base class for LLM providers."""
    
    @abstractmethod
    def complete(self, prompt: str, **kwargs) -> str:
        """Generate a completion for the given prompt."""
        pass
    
    @abstractmethod
    def chat(self, messages: List[Dict[str, str]], **kwargs) -> str:
        """Generate a response for a chat conversation."""
        pass


class OpenAIProvider(LLMProvider):
    """OpenAI API provider."""
    
    def __init__(self, api_key: Optional[str] = None, model: str = "gpt-4-turbo-preview"):
        self.api_key = api_key or os.getenv("OPENAI_API_KEY")
        self.model = model
        
        if not self.api_key:
            logger.warning("OPENAI_API_KEY not configured. OpenAI provider will fail on use.")
    
    def complete(self, prompt: str, temperature: float = 0.7, max_tokens: int = 4096) -> str:
        """Generate a completion."""
        from openai import OpenAI
        
        client = OpenAI(api_key=self.api_key)
        
        response = client.completions.create(
            model=self.model,
            prompt=prompt,
            temperature=temperature,
            max_tokens=max_tokens,
        )
        
        return response.choices[0].text.strip()
    
    def chat(self, messages: List[Dict[str, str]], temperature: float = 0.7, max_tokens: int = 4096) -> str:
        """Generate a chat response."""
        from openai import OpenAI
        
        client = OpenAI(api_key=self.api_key)
        
        # Convert to OpenAI format
        formatted_messages = []
        for msg in messages:
            if isinstance(msg, dict):
                formatted_messages.append(msg)
            else:
                formatted_messages.append({"role": "user", "content": msg})
        
        response = client.chat.completions.create(
            model=self.model,
            messages=formatted_messages,
            temperature=temperature,
            max_tokens=max_tokens,
        )
        
        return response.choices[0].message.content.strip()


class AnthropicProvider(LLMProvider):
    """Anthropic Claude API provider."""
    
    def __init__(self, api_key: Optional[str] = None, model: str = "claude-3-opus-20240229"):
        self.api_key = api_key or os.getenv("ANTHROPIC_API_KEY")
        self.model = model
        
        if not self.api_key:
            logger.warning("ANTHROPIC_API_KEY not configured. Anthropic provider will fail on use.")
    
    def complete(self, prompt: str, temperature: float = 0.7, max_tokens: int = 4096) -> str:
        """Generate a completion."""
        import anthropic
        
        client = anthropic.Anthropic(api_key=self.api_key)
        
        response = client.messages.create(
            model=self.model,
            max_tokens=max_tokens,
            messages=[{"role": "user", "content": prompt}],
            temperature=temperature,
        )
        
        return response.content[0].text.strip()
    
    def chat(self, messages: List[Dict[str, str]], temperature: float = 0.7, max_tokens: int = 4096) -> str:
        """Generate a chat response."""
        import anthropic
        
        client = anthropic.Anthropic(api_key=self.api_key)
        
        # Convert to Anthropic format (no system role in messages)
        formatted_messages = []
        system_prompt = ""
        
        for msg in messages:
            if isinstance(msg, dict):
                role = msg.get("role", "user")
                content = msg.get("content", "")
                
                if role == "system":
                    system_prompt = content
                else:
                    formatted_messages.append({"role": role, "content": content})
            else:
                formatted_messages.append({"role": "user", "content": msg})
        
        kwargs = {
            "model": self.model,
            "max_tokens": max_tokens,
            "messages": formatted_messages,
            "temperature": temperature,
        }
        
        if system_prompt:
            kwargs["system"] = system_prompt
        
        response = client.messages.create(**kwargs)
        
        return response.content[0].text.strip()


class LLMService:
    """
    Unified LLM service with provider abstraction.
    
    Auto-detects available providers and uses the first configured one.
    Falls back to heuristic mode if no API keys are available.
    """
    
    def __init__(
        self,
        provider: Optional[str] = None,
        openai_key: Optional[str] = None,
        anthropic_key: Optional[str] = None,
        model: Optional[str] = None,
    ):
        self.provider_name = provider or os.getenv("LLM_PROVIDER", "auto")
        self._provider: Optional[LLMProvider] = None
        self._use_heuristics = False
        
        # Try to initialize provider
        if self.provider_name == "auto":
            # Auto-detect: try OpenAI first, then Anthropic
            if openai_key or os.getenv("OPENAI_API_KEY"):
                self._provider = OpenAIProvider(api_key=openai_key, model=model)
                self.provider_name = "openai"
            elif anthropic_key or os.getenv("ANTHROPIC_API_KEY"):
                self._provider = AnthropicProvider(api_key=anthropic_key, model=model)
                self.provider_name = "anthropic"
            else:
                self._use_heuristics = True
                logger.info("No LLM API keys configured. Using heuristic mode.")
        elif self.provider_name == "openai":
            self._provider = OpenAIProvider(api_key=openai_key, model=model)
        elif self.provider_name == "anthropic":
            self._provider = AnthropicProvider(api_key=anthropic_key, model=model)
        else:
            self._use_heuristics = True
            logger.warning(f"Unknown LLM provider: {self.provider_name}. Using heuristics.")
    
    def complete(self, prompt: str, **kwargs) -> str:
        """Generate a completion."""
        if self._use_heuristics:
            return self._heuristic_complete(prompt)
        
        try:
            return self._provider.complete(prompt, **kwargs)
        except Exception as e:
            logger.error(f"LLM completion failed: {e}")
            return self._heuristic_complete(prompt)
    
    def chat(self, messages: List[Dict[str, str]], **kwargs) -> str:
        """Generate a chat response."""
        if self._use_heuristics:
            return self._heuristic_chat(messages)
        
        try:
            return self._provider.chat(messages, **kwargs)
        except Exception as e:
            logger.error(f"LLM chat failed: {e}")
            return self._heuristic_chat(messages)
    
    def _heuristic_complete(self, prompt: str) -> str:
        """Fallback heuristic completion (Phase 2 behavior)."""
        # Very basic: just echo back a structured version
        return f"[Mode heuristique] Reformulation: {prompt[:200]}..."
    
    def _heuristic_chat(self, messages: List[Dict[str, str]]) -> str:
        """Fallback heuristic chat (Phase 2 behavior)."""
        last_msg = messages[-1] if messages else ""
        content = last_msg.get("content", "") if isinstance(last_msg, dict) else str(last_msg)
        return f"[Mode heuristique] Réponse à: {content[:100]}..."
    
    def is_llm_available(self) -> bool:
        """Check if a real LLM is available (vs heuristic fallback)."""
        return not self._use_heuristics
    
    def get_provider_status(self) -> Dict[str, Any]:
        """Get the current provider status and configuration."""
        return {
            "provider": self.provider_name,
            "llm_available": self.is_llm_available(),
            "model": getattr(self._provider, 'model', None) if self._provider else None,
        }


# ============================================================================
# UNDERSTANDING AGENT - Updated with LLM
# ============================================================================

class UnderstandingAgentWithLLM:
    """
    §9 - Understanding Agent with LLM (Phase 3)
    
    Uses LLM to:
    - Reformulate user requests more accurately
    - Identify missing information contextually
    - Generate targeted clarification questions
    """
    
    name = "UnderstandingAgent"
    description = "Reformulates requests using LLM and assesses readiness"
    
    def __init__(self, llm_service: Optional[LLMService] = None):
        self.llm = llm_service or LLMService()
    
    def execute(self, context: Dict[str, Any]) -> Dict[str, Any]:
        """Execute understanding step."""
        raw_request = context.get("raw_request", "")
        objective = context.get("objective", "")
        data_sources = context.get("data_sources", [])
        
        # Use LLM for reformulation if available
        if self.llm.is_llm_available():
            reformulated = self._llm_reformulate(raw_request, objective)
            readiness_signals = self._llm_assess_readiness(raw_request, objective, data_sources)
        else:
            # Fallback to Phase 2 heuristics
            reformulated = self._heuristic_reformulate(raw_request)
            readiness_signals = self._heuristic_assess_readiness(raw_request, objective, data_sources)
        
        return {
            "status": "success",
            "summary": f"Reformulation: {reformulated[:180]}",
            "artifacts": [],
            "extra": {
                "reformulated_request": reformulated,
                "readiness_signals": readiness_signals,
                "llm_used": self.llm.is_llm_available(),
            },
        }
    
    def _llm_reformulate(self, raw_request: str, objective: str) -> str:
        """Use LLM to reformulate the request."""
        prompt = f"""Tu es un assistant de travail intelligent. Reformule la demande suivante de manière claire et structurée :

Demande brute : {raw_request}
Objectif déclaré : {objective or "Non spécifié"}

Fournis une reformulation en 2-3 phrases maximum qui capture l'essentiel de la demande."""
        
        return self.llm.complete(prompt, temperature=0.5)
    
    def _llm_assess_readiness(
        self,
        raw_request: str,
        objective: str,
        data_sources: List,
    ) -> Dict[str, float]:
        """Use LLM to assess readiness dimensions."""
        prompt = f"""Évalue la préparation de cette tâche sur les dimensions suivantes (0.0 à 1.0) :
- objectif : clarté de l'objectif
- contexte : informations contextuelles suffisantes
- donnees : sources de données disponibles
- livrables : définition claire des livrables attendus

Demande : {raw_request}
Objectif : {objective or "Non spécifié"}
Sources de données : {len(data_sources)} fichier(s)

Réponds UNIQUEMENT au format JSON : {{"objectif": 0.X, "contexte": 0.X, "donnees": 0.X, "livrables": 0.X}}"""
        
        try:
            response = self.llm.complete(prompt, temperature=0.3)
            # Extract JSON from response
            start = response.find("{")
            end = response.rfind("}") + 1
            if start >= 0 and end > start:
                return json.loads(response[start:end])
        except Exception as e:
            logger.warning(f"LLM readiness assessment failed: {e}")
        
        # Fallback
        return self._heuristic_assess_readiness(raw_request, objective, data_sources)
    
    def _heuristic_reformulate(self, raw_request: str) -> str:
        """Phase 2 heuristic reformulation."""
        return f"Reformulation (heuristique): {raw_request[:180]}"
    
    def _heuristic_assess_readiness(
        self,
        raw_request: str,
        objective: str,
        data_sources: List,
    ) -> Dict[str, float]:
        """Phase 2 heuristic readiness assessment."""
        return {
            "objectif": 0.8 if objective else (0.5 if len(raw_request) > 40 else 0.3),
            "contexte": min(1.0, len(raw_request) / 300),
            "donnees": 0.9 if data_sources else 0.2,
            "livrables": 0.6,
        }
    
    def generate_clarification_questions(
        self,
        task_type: str,
        readiness_signals: Dict[str, float],
        missing_critical: List[str],
    ) -> List[str]:
        """Generate targeted clarification questions."""
        if self.llm.is_llm_available():
            return self._llm_generate_questions(task_type, readiness_signals, missing_critical)
        else:
            return self._heuristic_generate_questions(task_type, missing_critical)
    
    def _llm_generate_questions(
        self,
        task_type: str,
        readiness_signals: Dict[str, float],
        missing_critical: List[str],
    ) -> List[str]:
        """Use LLM to generate contextual questions."""
        prompt = f"""Génère 2-3 questions de clarification pour une tâche de type "{task_type}".
Dimensions faibles : {missing_critical}
Scores : {json.dumps(readiness_signals)}

Questions concises et actionnables."""
        
        response = self.llm.complete(prompt, temperature=0.7)
        # Parse bullet points
        questions = [q.strip().lstrip("•-").strip() for q in response.split("\n") if q.strip()]
        return questions[:3]
    
    def _heuristic_generate_questions(
        self,
        task_type: str,
        missing_critical: List[str],
    ) -> List[str]:
        """Phase 2 heuristic questions."""
        questions = []
        if "objectif" in missing_critical:
            questions.append("Quel est l'objectif principal de cette analyse ?")
        if "donnees" in missing_critical:
            questions.append("Quelles sont les sources de données disponibles ?")
        if "livrables" in missing_critical:
            questions.append("Quels livrables attendez-vous (rapport, présentation, autres) ?")
        return questions or ["Pouvez-vous préciser votre demande ?"]
    
    def get_capabilities(self) -> List[str]:
        base = ["request_reformulation", "readiness_assessment", "gap_identification"]
        if self.llm.is_llm_available():
            base.extend(["llm_enhanced_understanding", "contextual_questions"])
        return base


# ============================================================================
# PLANNING AGENT - Updated with LLM
# ============================================================================

class PlanningAgentWithLLM:
    """
    §9 - Planning Agent with LLM (Phase 3)
    
    Uses LLM to generate execution plans based on task type and context.
    """
    
    name = "PlanningAgent"
    description = "Generates execution plans using LLM"
    
    def __init__(self, llm_service: Optional[LLMService] = None):
        self.llm = llm_service or LLMService()
    
    def execute(self, context: Dict[str, Any]) -> Dict[str, Any]:
        """Generate or adjust a plan."""
        task_type = context.get("task_type", "autre")
        objective = context.get("objective", "")
        constraints = context.get("hard_constraints", [])
        
        if self.llm.is_llm_available():
            plan_steps = self._llm_generate_plan(task_type, objective, constraints)
            summary = f"Plan généré par LLM avec {len(plan_steps)} étapes."
        else:
            plan_steps = self._heuristic_plan(task_type)
            summary = "Plan heuristique (LLM non disponible)."
        
        return {
            "status": "success",
            "summary": summary,
            "artifacts": [],
            "extra": {
                "plan_steps": plan_steps,
                "llm_used": self.llm.is_llm_available(),
            },
        }
    
    def _llm_generate_plan(
        self,
        task_type: str,
        objective: str,
        constraints: List[str],
    ) -> List[Dict[str, Any]]:
        """Use LLM to generate a task-specific plan."""
        prompt = f"""Génère un plan d'exécution pour une tâche de type "{task_type}".
Objectif : {objective}
Contraintes : {constraints}

Le plan doit être une liste d'étapes avec :
- type : le type d'étape (analyse, redaction, presentation, validation)
- description : ce qui sera fait
- is_critical : true/false

Réponds UNIQUEMENT au format JSON : [{"type": "...", "description": "...", "is_critical": false}]"""
        
        try:
            response = self.llm.complete(prompt, temperature=0.5)
            start = response.find("[")
            end = response.rfind("]") + 1
            if start >= 0 and end > start:
                return json.loads(response[start:end])
        except Exception as e:
            logger.warning(f"LLM plan generation failed: {e}")
        
        return self._heuristic_plan(task_type)
    
    def _heuristic_plan(self, task_type: str) -> List[Dict[str, Any]]:
        """Phase 2 heuristic plan."""
        # Standard plan template based on task type
        if task_type == "analyse_donnees":
            return [
                {"type": "analyse", "description": "Nettoyage et analyse des données", "is_critical": True},
                {"type": "redaction", "description": "Rédaction du rapport", "is_critical": True},
                {"type": "presentation", "description": "Création de la présentation", "is_critical": False},
                {"type": "validation", "description": "Contrôle qualité", "is_critical": True},
            ]
        else:
            return [
                {"type": "recherche", "description": "Recherche documentaire", "is_critical": False},
                {"type": "redaction", "description": "Rédaction du contenu", "is_critical": True},
                {"type": "validation", "description": "Contrôle qualité", "is_critical": True},
            ]
    
    def get_capabilities(self) -> List[str]:
        base = ["plan_generation", "autonomy_proposal", "dependency_mapping"]
        if self.llm.is_llm_available():
            base.extend(["llm_enhanced_planning", "adaptive_planning"])
        return base
