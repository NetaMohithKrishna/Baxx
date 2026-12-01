def check(name, fn):
    try:
        print(f"  [OK]   {name}: {fn()}")
    except Exception as e:
        print(f"  [FAIL] {name}: {type(e).__name__}: {e}")

def main():
    print("=== Subsystem verification ===\n")

    def integration():
        from core.integration.manager import IntegrationManager
        return f"{len(IntegrationManager().registry.all())} records"
    check("integration", integration)

    def resources():
        from core.resources.builtins import build_default_resource_manager
        return f"{[r.spec.name for r in build_default_resource_manager().registry.all()]}"
    check("resources.builtins", resources)

    def activation():
        from core.activation.manager import ActivationManager
        from core.integration.registry import IntegrationRegistry
        from core.resources.capabilities import CapabilityRegistry
        from core.resources.manager import ResourceManager
        from core.resources.registry import ResourceRegistry
        ir = IntegrationRegistry(); cr = CapabilityRegistry(ir)
        rm = ResourceManager(ResourceRegistry(), cr)
        return f"{len(ActivationManager(ir, cr, rm).all_records())} records"
    check("activation.manager", activation)

    def planner():
        from core.planner.planner import Planner
        from core.planner.validator import PlannerValidator
        return "imports OK"
    check("planner", planner)

    def agents():
        from core.agents.orchestrator import CodingFeedbackLoop
        return "imports OK"
    check("agents.orchestrator", agents)

    def research():
        from core.research.manager import ResearchManager
        from core.research.deep_research import DeepResearchManager
        return "imports OK"
    check("research", research)

    def research_internals():
        from core.research import (cache, evidence, fetcher, grounding,
            hybrid_client, hybrid_pipeline, policy, ranker,
            retrieved_verifier, storm_planner, synthesizer, types, web)
        return "all 13 OK"
    check("research internals", research_internals)

    def mcp_and_ui():
        from core.mcp import MCPManager, MCPStdioClient, MCPHttpClient
        from core.installer import RepoInstaller
        from core.ui.server import BaxxUIApp
        return "imports OK"
    check("mcp & ui", mcp_and_ui)

    def nlu_extras():
        from core.nlu import bir, duckling_layer, normalizer, spacy_layer
        return "all 4 OK"
    check("nlu extras", nlu_extras)

    def management():
        from core.management import lifecycle, manager, manifest, packages
        return "all 4 OK"
    check("management", management)

    def compute():
        from core.compute import ComputeManager, ComputeRequest, TaskKind
        plan = ComputeManager().plan(ComputeRequest(kind=TaskKind.LLM, preferred_accelerator="auto"))
        return f"plan: {plan.accelerator}"
    check("compute", compute)

if __name__ == "__main__":
    main()
