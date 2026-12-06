"""Create a source-only, credential-free package for a private web repository."""

from __future__ import annotations

import argparse
from pathlib import Path
import zipfile


PROJECT_ROOT = Path(__file__).resolve().parent
SOURCE_FILES = (
    ".gitignore", ".env.example", "WEB_DEMO_GUIDE.md",
    "requirements.txt",
    "web_demo_app.py", "web_demo_runner.py", "web_demo_reporting.py", "web_demo_job.py",
    "main.py", "config.py", "run_audit.py", "io_utils.py", "build_vector_db.py",
    "contingency_manual.txt",
    "ai_layer/agents.py", "ai_layer/decision_schema.py", "ai_layer/policy_store.py",
    "ai_layer/twin_interface.py",
    "digital_twin/__init__.py", "digital_twin/models.py", "digital_twin/randomness.py",
    "digital_twin/telemetry.py",
    "experiments/__init__.py", "experiments/metrics.py",
)
ARCHIVE_NAMES = {"WEB_DEMO_GUIDE.md": "README.md"}


def package_web_demo(destination: Path) -> tuple[Path, int]:
    """Archive only named source files; never include secrets or run outputs."""
    destination = Path(destination).resolve()
    if destination.exists():
        raise FileExistsError(f"Refusing to overwrite: {destination}")
    for name in SOURCE_FILES:
        if not (PROJECT_ROOT / name).is_file():
            raise FileNotFoundError(PROJECT_ROOT / name)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(destination, "x", compression=zipfile.ZIP_DEFLATED) as archive:
        for name in SOURCE_FILES:
            archive_name = ARCHIVE_NAMES.get(name, name)
            archive.write(PROJECT_ROOT / name,
                          arcname=f"supply_chain_web_demo/{archive_name}")
    return destination, len(SOURCE_FILES)


def main() -> None:
    parser = argparse.ArgumentParser(description="Package the private Streamlit demonstration.")
    parser.add_argument("--output", type=Path,
                        default=PROJECT_ROOT / "dist" / "web_demo_deploy.zip")
    options = parser.parse_args()
    destination, count = package_web_demo(options.output)
    print(f"Created {destination} with {count} whitelisted files.")
    print("The archive excludes .env, local secrets, Chroma data and simulation outputs.")


if __name__ == "__main__":
    main()
