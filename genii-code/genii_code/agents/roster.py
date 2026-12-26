"""The specialist agents: who is responsible for what.

An agent is a role with a responsibility and the files that go with it. Without a model, the roles
describe which part of the built-in engine produced or owns something. With a model, each role that has
work to do is run as its own conversation, with these instructions and only its own files writable.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Agent:
    id: str
    name: str
    responsibility: str
    #: Additional instructions when a model plays the role.
    guidance: str = ""


ROSTER: tuple[Agent, ...] = (
    Agent("architect", "Principal Architect", "Specification, structure, interfaces between components, build configuration",
          "Keep the number of components and dependencies small. Define each interface precisely enough that both sides can be written independently."),
    Agent("python", "Python Engineer", "Python packages and services", "Type every public function. Use the standard library where it is enough. Follow the project's ruff configuration."),
    Agent("rust", "Rust Engineer", "Rust crates", "No unsafe code outside a foreign-function boundary, and a safety comment there. Return errors instead of panicking."),
    Agent("cpp", "C/C++ Engineer", "C and C++ libraries and programs", "Compile without warnings. State ownership of every pointer. Check every allocation and size calculation."),
    Agent("kotlin", "Kotlin Engineer", "Kotlin and Java applications", "Keep user-interface state in one place and test it without a window."),
    Agent("javascript", "JavaScript/TypeScript Engineer", "Web front ends and Node.js services", "Use strict TypeScript. Never insert unescaped data into HTML."),
    Agent("r", "R Engineer", "R packages and statistical analysis", "Report the method, its assumptions and the uncertainty with every estimate."),
    Agent("julia", "Julia Engineer", "Julia packages for numerical work", "Write type-stable functions."),
    Agent("database", "SQL/Database Engineer", "Schemas, migrations and queries", "Enforce rules with constraints. Never edit a migration that has been applied; add a new one."),
    Agent("ml", "Machine Learning Engineer", "Data preparation, training and evaluation", "Separate training from test data before looking at either. Fix random seeds and record them."),
    Agent("systems", "Systems Engineer", "Hardware description, embedded and low-level code, shell scripts", "Test in simulation. State timing and resource assumptions."),
    Agent("testing", "Testing Engineer", "Tests, test data and test results", "Test behaviour, not implementation. A test must be able to fail. Never weaken a test to make it pass."),
    Agent("security", "Security Engineer", "Security review, dependency audit", "Report only what you can point to in the code, with the consequence."),
    Agent("performance", "Performance Engineer", "Benchmarks and optimisation", "Measure before and after. Keep results numerically equal within the stated tolerance."),
    Agent("documentation", "Documentation Engineer", "README and documents", "Describe what exists. Every command in a document must have been run."),
    Agent("release", "Release Engineer", "Export, manifest, version control", ""),
)  # fmt: skip
AGENTS = {a.id: a for a in ROSTER}


def name_of(agent: str) -> str:
    return AGENTS[agent].name if agent in AGENTS else agent
