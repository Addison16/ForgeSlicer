"""One clean process per slice. Only the parent schedules jobs and updates the DB."""

import json
import sys

from . import mesh, orca
from .store import JOBS, MODELS, PROFILES, get


def report(**data):
    print(json.dumps(data, allow_nan=False), flush=True)


def run(job_id):
    job = get("jobs", job_id)
    model = get("models", job["model"])
    directory = JOBS / job_id
    machine = next(m for m in orca.machines() if m["id"] == job["machine"])
    stl = directory / "prepared.stl"
    code = directory / "print.gcode"
    report(progress=3)
    try:
        mesh.export_stl(
            MODELS / model["id"] / model["file"],
            stl,
            plate=job["plate"],
            scale=job["scale"],
            rotate=job["rotate"],
            bounds=tuple(machine[k] for k in ("width", "depth", "height")),
        )
        report(progress=12)
        if job.get("kind") == "project":
            metrics = orca.export_project(
                stl,
                directory / "project.3mf",
                job["machine"],
                job["options"],
                PROFILES,
                lambda p: report(progress=min(94, 12 + int(p * 0.82))),
                custom=job.get("print_code"),
            )
            report(metrics=metrics)
            return
        metrics = orca.slice_model(
            stl,
            code,
            job["machine"],
            job["options"],
            PROFILES,
            lambda p: report(progress=min(94, 12 + int(p * 0.82))),
            custom=job.get("print_code"),
        )
        report(progress=95)
        metrics["layers"] = mesh.index_gcode(
            code, directory / "index", bounds=tuple(machine[k] for k in ("width", "depth", "height"))
        )
        if not metrics["layers"]:
            raise ValueError("No printable layers. Check your orientation and settings.")
        report(metrics=metrics)
    finally:
        stl.unlink(missing_ok=True)


if __name__ == "__main__":
    try:
        run(sys.argv[1])
    except (ValueError, RuntimeError) as e:
        report(error=str(e)[:600])
        sys.exit(1)
    except Exception:
        import traceback

        traceback.print_exc()
        report(error="Unable to slice. Review the server log and check the selected profiles.")
        sys.exit(1)
