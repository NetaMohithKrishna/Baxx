import json
import multiprocessing
import tempfile
import unittest
from pathlib import Path

from core.integration.models import IntegrationState
from core.integration.registry import (
    IntegrationRegistry,
    RegistryLoadError,
)


def _discover_worker(path: str, name: str) -> None:
    IntegrationRegistry(path).discover(name)


class IntegrationRegistryConsistencyTests(unittest.TestCase):
    def test_second_instance_sees_new_record_and_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "registry.json"
            first = IntegrationRegistry(path)
            second = IntegrationRegistry(path)

            first.discover("test_tool")
            first.create_proposal("test_tool")
            first.approve("test_tool", ["test_capability"])
            first.mark_integrated("test_tool")

            record = second.get("test_tool")
            self.assertIsNotNone(record)
            self.assertEqual(record.state, IntegrationState.INTEGRATED)

    def test_proposal_cannot_reset_approved_or_later_states(self):
        for state in (
            IntegrationState.APPROVED,
            IntegrationState.INTEGRATED,
            IntegrationState.DISABLED,
        ):
            with self.subTest(state=state.value):
                with tempfile.TemporaryDirectory() as tmp:
                    path = Path(tmp) / "registry.json"
                    registry = IntegrationRegistry(path)
                    registry.discover("tool_a")
                    registry.create_proposal("tool_a")
                    registry.approve("tool_a", ["capability"])

                    if state == IntegrationState.INTEGRATED:
                        registry.mark_integrated("tool_a")
                    elif state == IntegrationState.DISABLED:
                        registry.disable("tool_a")

                    before = registry.get("tool_a")
                    with self.assertRaises(ValueError):
                        registry.create_proposal("tool_a")

                    after = registry.get("tool_a")
                    self.assertEqual(after.state, before.state)
                    self.assertEqual(after.capabilities, before.capabilities)

    def test_pending_proposal_can_be_refreshed(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "registry.json"
            registry = IntegrationRegistry(path)
            registry.discover("tool_a")
            registry.create_proposal("tool_a")

            proposal = registry.create_proposal("tool_a")

            self.assertEqual(
                proposal["state"],
                IntegrationState.AWAITING_APPROVAL.value,
            )

    def test_repeated_discovery_preserves_existing_metadata_and_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "registry.json"
            registry = IntegrationRegistry(path)

            registry.discover(
                "tool_a",
                version="1.2",
                description="Original description",
            )
            registry.create_proposal("tool_a")
            registry.approve("tool_a", ["capability_a"])
            registry.mark_integrated("tool_a")

            registry.discover(
                "tool_a",
                version="9.9",
                description="Replacement description",
            )

            record = registry.get("tool_a")
            self.assertEqual(record.version, "1.2")
            self.assertEqual(record.description, "Original description")
            self.assertEqual(record.state, IntegrationState.INTEGRATED)
            self.assertEqual(record.capabilities, ["capability_a"])

    def test_mutating_returned_record_does_not_change_saved_registry(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "registry.json"
            registry = IntegrationRegistry(path)
            registry.discover("tool_a")

            returned = registry.get("tool_a")
            returned.state = IntegrationState.DISABLED
            returned.capabilities.append("injected_capability")

            fresh_registry = IntegrationRegistry(path)
            fresh = fresh_registry.get("tool_a")
            self.assertEqual(fresh.state, IntegrationState.DISCOVERED)
            self.assertEqual(fresh.capabilities, [])

    def test_get_returns_defensive_copy_of_nested_record_data(self):
        with tempfile.TemporaryDirectory() as tmp:
            registry = IntegrationRegistry(Path(tmp) / "registry.json")
            registry.discover("tool_a")

            returned = registry.get("tool_a")
            returned.capabilities.append("injected_capability")
            returned.evidence.capability_usage["injected_capability"] = 1
            returned.evidence.workflow_usage["injected_workflow"] = 1

            cached = registry._records["tool_a"]
            self.assertEqual(cached.capabilities, [])
            self.assertEqual(cached.evidence.capability_usage, {})
            self.assertEqual(cached.evidence.workflow_usage, {})

    def test_all_returns_defensive_copies_of_records(self):
        with tempfile.TemporaryDirectory() as tmp:
            registry = IntegrationRegistry(Path(tmp) / "registry.json")
            registry.discover("tool_a", description="Original")
            registry.discover("tool_b", description="Also original")

            returned_records = registry.all()
            returned_records[0].description = "Changed"
            returned_records[0].capabilities.append("injected_capability")
            returned_records[1].evidence.capability_usage["injected"] = 1

            self.assertEqual(
                registry._records["tool_a"].description,
                "Original",
            )
            self.assertEqual(registry._records["tool_a"].capabilities, [])
            self.assertEqual(
                registry._records["tool_b"].evidence.capability_usage,
                {},
            )

    def test_discover_returns_a_defensive_copy(self):
        with tempfile.TemporaryDirectory() as tmp:
            registry = IntegrationRegistry(Path(tmp) / "registry.json")
            returned = registry.discover("tool_a")
            returned.description = "Changed"
            returned.capabilities.append("injected_capability")

            self.assertEqual(registry._records["tool_a"].description, "")
            self.assertEqual(registry._records["tool_a"].capabilities, [])

    def test_sequential_writes_preserve_records(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "registry.json"
            first = IntegrationRegistry(path)
            second = IntegrationRegistry(path)

            first.discover("tool_a")
            second.discover("tool_b")

            self.assertIsNotNone(first.get("tool_a"))
            self.assertIsNotNone(first.get("tool_b"))
            self.assertIsNotNone(second.get("tool_a"))
            self.assertIsNotNone(second.get("tool_b"))

            first.create_proposal("tool_a")
            first.approve("tool_a", ["test_capability"])
            first.mark_integrated("tool_a")
            second.disable("tool_a")

            self.assertEqual(
                first.get("tool_a").state,
                IntegrationState.DISABLED,
            )
            self.assertIsNotNone(first.get("tool_b"))

    def test_concurrent_processes_preserve_all_records(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = str(Path(tmp) / "registry.json")
            process_count = 8
            context = multiprocessing.get_context("spawn")
            processes = [
                context.Process(
                    target=_discover_worker,
                    args=(path, f"tool_{index}"),
                )
                for index in range(process_count)
            ]

            for process in processes:
                process.start()
            for process in processes:
                process.join(20)

            for process in processes:
                if process.is_alive():
                    process.terminate()
                    process.join()
                    self.fail("A registry writer process timed out")
                self.assertEqual(process.exitcode, 0)

            records = IntegrationRegistry(path).all()
            self.assertEqual(
                {record.name for record in records},
                {f"tool_{index}" for index in range(process_count)},
            )

    def test_malformed_json_blocks_mutations(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "registry.json"
            registry = IntegrationRegistry(path)
            registry.discover("tool_a")

            original = b'{"tool_a": '
            path.write_bytes(original)

            with self.assertRaises(RegistryLoadError):
                registry.discover("tool_b")

            self.assertEqual(path.read_bytes(), original)

    def test_saved_json_is_valid(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "registry.json"
            registry = IntegrationRegistry(path)
            registry.discover("test_tool")

            data = json.loads(path.read_text(encoding="utf-8"))
            self.assertIn("test_tool", data)


    def test_rejects_record_name_mismatch(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "registry.json"
            original = {
                "tool_a": {
                    "name": "tool_b",
                    "state": "discovered",
                }
            }
            path.write_text(json.dumps(original), encoding="utf-8")

            with self.assertRaises(RegistryLoadError):
                IntegrationRegistry(path)

            self.assertEqual(json.loads(path.read_text()), original)

    def test_rejects_invalid_usage_counts(self):
        for count in [True, -1, 1.5, "2"]:
            with self.subTest(count=count):
                with tempfile.TemporaryDirectory() as tmp:
                    path = Path(tmp) / "registry.json"
                    path.write_text(
                        json.dumps({
                            "tool_a": {
                                "name": "tool_a",
                                "evidence": {"total_uses": count},
                            }
                        }),
                        encoding="utf-8",
                    )

                    with self.assertRaises(RegistryLoadError):
                        IntegrationRegistry(path)

    def test_rejects_invalid_confidence(self):
        for confidence in [True, float("nan"), float("inf"), -0.1, 1.1]:
            with self.subTest(confidence=confidence):
                with tempfile.TemporaryDirectory() as tmp:
                    path = Path(tmp) / "registry.json"
                    path.write_text(
                        json.dumps({
                            "tool_a": {
                                "name": "tool_a",
                                "confidence": confidence,
                            }
                        }),
                        encoding="utf-8",
                    )

                    with self.assertRaises(RegistryLoadError):
                        IntegrationRegistry(path)


def _hold_registry_lock(path: str, acquired, release) -> None:
    registry = IntegrationRegistry(path)
    with registry._file_lock():
        acquired.set()
        release.wait(5)


def _read_registry_worker(path: str, result_queue) -> None:
    try:
        registry = IntegrationRegistry(path)
        registry.all()
        result_queue.put("ok")
    except Exception as exc:
        result_queue.put(f"{type(exc).__name__}: {exc}")


class IntegrationRegistryLockContentionTests(unittest.TestCase):
    def test_waiter_acquires_lock_after_holder_releases(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = str(Path(tmp) / "registry.json")
            IntegrationRegistry(path)

            context = multiprocessing.get_context("spawn")
            acquired = context.Event()
            release = context.Event()
            result_queue = context.Queue()

            holder = context.Process(
                target=_hold_registry_lock,
                args=(path, acquired, release),
            )
            waiter = context.Process(
                target=_read_registry_worker,
                args=(path, result_queue),
            )

            holder.start()
            try:
                self.assertTrue(acquired.wait(5), "Holder did not acquire lock")
                waiter.start()
                release.set()

                holder.join(5)
                waiter.join(10)

                self.assertFalse(holder.is_alive(), "Holder did not exit")
                self.assertFalse(waiter.is_alive(), "Waiter did not exit")
                self.assertEqual(holder.exitcode, 0)
                self.assertEqual(waiter.exitcode, 0)
                self.assertEqual(result_queue.get(timeout=2), "ok")
            finally:
                release.set()
                for process in (holder, waiter):
                    if process.is_alive():
                        process.terminate()
                        process.join()

    @unittest.skipUnless(__import__("os").name == "nt", "Windows-only timeout")
    def test_windows_lock_timeout_is_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = str(Path(tmp) / "registry.json")
            registry = IntegrationRegistry(path)

            context = multiprocessing.get_context("spawn")
            acquired = context.Event()
            release = context.Event()

            holder = context.Process(
                target=_hold_registry_lock,
                args=(path, acquired, release),
            )
            holder.start()
            try:
                self.assertTrue(acquired.wait(5), "Holder did not acquire lock")

                with self.assertRaises(TimeoutError):
                    with registry._file_lock(timeout=0.25):
                        self.fail("Lock unexpectedly acquired while held")
            finally:
                release.set()
                holder.join(5)
                if holder.is_alive():
                    holder.terminate()
                    holder.join()
                self.assertEqual(holder.exitcode, 0)

if __name__ == "__main__":
    unittest.main()
