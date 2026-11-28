"""CLI dispatcher for subsystems not wired into baxx.py's main handler.
Single-line hook in baxx.handle() → this. Nothing else changes."""
from __future__ import annotations
import json
import os
from pathlib import Path


def handle_subsystem_command(baxx, user_input: str) -> bool:
    text = user_input.strip()
    if not text.startswith("/"):
        return False
    parts = text.split(maxsplit=1)
    cmd = parts[0].lower()
    rest = parts[1] if len(parts) > 1 else ""

    handlers = {
        "/subsystems": _cmd_subsystems,
        "/resources":  _cmd_resources,
        "/activation": _cmd_activation,
        "/activate":   _cmd_activate,
        "/deactivate": _cmd_deactivate,
        "/plan":       _cmd_plan,
        "/agents":     _cmd_agents,
        "/research":   _cmd_research,
        "/nlu":        _cmd_nlu,
        "/tools":      _cmd_tools,
    }

    # Lazy import so a broken providers package doesn't break all
    # slash commands. If import fails, providers/chain commands are
    # simply absent rather than crashing the dispatcher.
    try:
        from core.providers import (
            _cmd_providers, _cmd_chains,
        )
        handlers["/providers"] = _cmd_providers
        handlers["/chains"] = _cmd_chains
    except Exception:
        pass
    fn = handlers.get(cmd)
    if fn is None:
        return False
    try:
        fn(baxx, rest)
    except Exception as exc:
        print(f"[{cmd}] error: {type(exc).__name__}: {exc}")
    return True


def _cmd_subsystems(baxx, rest):
    print()
    print("=== SUBSYSTEMS ===")

    def _check_integration():
        from core.integration.manager import IntegrationManager
        print(f"{len(IntegrationManager().registry.all())} records")

    def _check_resources():
        from core.resources.builtins import build_default_resource_manager
        m = build_default_resource_manager()
        print([r.spec.name for r in m.registry.all()])

    def _check_activation():
        mgr = getattr(baxx, "activation_manager", None)
        if mgr:
            records = mgr.all_records()
            active = sum(1 for r in records if r.state.value == "active")
            print(f"{len(records)} records ({active} active)")
        else:
            from core.activation.manager import ActivationManager  # noqa: F401
            print("importable")

    def _check_planner():
        from core.planner.validator import PlannerValidator
        PlannerValidator()
        print("schema OK")

    def _check_agents():
        from core.agents.orchestrator import CodingFeedbackLoop  # noqa: F401
        print("importable")

    def _check_research():
        from core.research.manager import ResearchManager  # noqa: F401
        print("importable")

    def _check_management():
        from core.management import (  # noqa: F401
            lifecycle, manager, manifest, packages,
        )
        print("all 4 OK")

    def _check_compute():
        from core.compute import ComputeManager, ComputeRequest, TaskKind
        p = ComputeManager().plan(
            ComputeRequest(kind=TaskKind.LLM, preferred_accelerator="auto")
        )
        print(p.accelerator)

    checks = [
        ("integration", _check_integration),
        ("resources",   _check_resources),
        ("activation",  _check_activation),
        ("planner",     _check_planner),
        ("agents",      _check_agents),
        ("research",    _check_research),
        ("management",  _check_management),
        ("compute",     _check_compute),
    ]
    for name, fn in checks:
        try:
            fn()
        except Exception as e:
            print(f"  [FAIL] {name}: {type(e).__name__}: {e}")
    print()


def _cmd_resources(baxx, rest):
    from core.resources.builtins import build_default_resource_manager
    mgr = build_default_resource_manager()
    print()
    print("=== RESOURCES ===")
    for r in mgr.registry.all():
        print(f"  {r.spec.name}: state={r.state.name} deps={r.spec.dependencies}")
    print()


def _cmd_activation(baxx, rest):
    mgr = getattr(baxx, "activation_manager", None)
    if not mgr:
        print("ActivationManager not attached to Baxx.")
        return
    records = mgr.all_records()
    print()
    print("=== ACTIVATION RECORDS ===")
    if not records:
        print("  No activation records.")
    for r in records:
        caps = ", ".join(r.activated_capabilities) if r.activated_capabilities else "none"
        res = ", ".join(r.resources_started) if r.resources_started else "none"
        print(f"  {r.package_id}: state={r.state.value} capabilities=[{caps}] resources=[{res}]")
    print()


def _cmd_activate(baxx, rest):
    tool = rest.strip()
    if not tool:
        print("Usage: /activate <tool_or_package>")
        return
    mgr = getattr(baxx, "activation_manager", None)
    if not mgr:
        print("ActivationManager not attached to Baxx.")
        return
    try:
        res = mgr.activate_tool(tool)
        print(f"[{tool}] {res.message} (state={res.state.value})")
    except Exception as exc:
        print(f"[{tool}] activation error: {exc}")


def _cmd_deactivate(baxx, rest):
    tool = rest.strip()
    if not tool:
        print("Usage: /deactivate <tool_or_package>")
        return
    mgr = getattr(baxx, "activation_manager", None)
    if not mgr:
        print("ActivationManager not attached to Baxx.")
        return
    try:
        res = mgr.deactivate(tool)
        print(f"[{tool}] {res.message} (state={res.state.value})")
    except Exception as exc:
        print(f"[{tool}] deactivation error: {exc}")


def _cmd_plan(baxx, rest):
    if not rest:
        print("Usage: /plan [-x] <task description>")
        return

    execute = False
    tokens = rest.split(None, 1)
    if tokens[0] in ("-x", "--execute"):
        execute = True
        rest = tokens[1] if len(tokens) > 1 else ""
        if not rest:
            print("Usage: /plan [-x] <task description>")
            return

    if hasattr(baxx, "runtime") and baxx.runtime and not baxx.runtime.is_healthy():
        baxx.runtime.start()

    from core.planner.planner import Planner
    plan = Planner().plan(rest)
    print()
    print("=== PLAN ===")
    print(json.dumps(plan, indent=2))
    print()

    if execute and hasattr(baxx, "dispatcher") and baxx.dispatcher:
        dispatched, result = baxx.dispatcher.dispatch_plan(plan, rest)
        if dispatched and result:
            print("=== EXECUTION ===")
            print(result)
            print()


def _cmd_agents(baxx, rest):
    if not rest or "|" not in rest:
        print("Usage: /agents <task> | <test command>")
        return
    task, test_cmd = [p.strip() for p in rest.split("|", 1)]

    ws_env = os.environ.get("BAXX_AGENT_WORKSPACE")
    workspace = Path(ws_env) if ws_env else (Path.cwd() / "workspace" / "aider")
    workspace.mkdir(parents=True, exist_ok=True)

    if hasattr(baxx, "runtime") and baxx.runtime and not baxx.runtime.is_healthy():
        baxx.runtime.start()

    from core.agents.orchestrator import CodingFeedbackLoop, AgentLoopConfig
    loop = CodingFeedbackLoop(workspace=workspace, config=AgentLoopConfig())
    r = loop.run(task=task, test_command=test_cmd)
    print()
    print("=== AGENT ===")
    print(f"  ok         : {r.ok}")
    print(f"  iterations : {r.iterations}")
    print(f"  elapsed    : {r.elapsed_seconds:.1f}s")
    if r.error:
        print(f"  error      : {r.error}")
    if r.final_test:
        print(f"  test passed: {r.final_test.passed}")
    print()


def _cmd_research(baxx, rest):
    if not rest:
        print("Usage: /research <query>")
        return

    if hasattr(baxx, "runtime") and baxx.runtime and not baxx.runtime.is_healthy():
        baxx.runtime.start()

    from core.research.manager import ResearchManager
    r = ResearchManager().research(rest)
    print()
    print("=== RESEARCH ===")
    print(r.answer)
    print()


def _cmd_tools(baxx, rest):
    cap_reg = getattr(baxx, "capability_registry", None)
    act_mgr = getattr(baxx, "activation_manager", None)
    gate    = getattr(baxx, "tool_gate", None)

    print()
    print("=== REGISTERED CAPABILITIES ===")
    if cap_reg is None:
        print("  CapabilityRegistry not attached.")
        print()
        return

    bindings = cap_reg.all()
    if not bindings:
        print("  No capabilities registered.")
        print()
        return

    # Build activation index (tool_name → state)
    act_index: dict[str, str] = {}
    if act_mgr:
        for rec in act_mgr.all_records():
            for cap in (rec.activated_capabilities or []):
                act_index[cap] = rec.state.value
            # Also index by package_id directly
            act_index[rec.package_id] = rec.state.value

    gate_mode = gate.mode if gate else "unknown"

    for b in sorted(bindings, key=lambda x: x.capability):
        # Check activation: by capability name, then by tool_name
        state = (
            act_index.get(b.capability)
            or act_index.get(b.tool_name)
            or "active"          # built-ins bootstrapped at startup
        )
        status_icon = "✓" if state == "active" else "✗"
        print(
            f"  {status_icon} {b.capability:<20s} "
            f"tool={b.tool_name}  resource={b.resource_name}  "
            f"priority={b.priority}  state={state}"
        )

    print()
    print(f"  Gate mode : {gate_mode}")
    print()


def _cmd_nlu(baxx, rest):
    if not rest:
        print("Usage: /nlu <text>"); return
    from core.nlu.canonicalizer import Canonicalizer
    bir = Canonicalizer().parse(rest)
    print(); print("=== NLU ===")
    print(f"  route      : {bir.route}")
    print(f"  intent     : {bir.intent}")
    print(f"  confidence : {bir.confidence}")
    print(f"  entities   : {bir.entities}")
    print()
