# Skill: Interface & Encapsulation Architect

## Description
This skill transforms the Antigravity agent into a strict Software Architect. Whenever the user asks to "encapsulate a feature", "design an interface", or "refactor for modularity", the agent MUST apply the Principles of Boundary Definition and Information Hiding before writing any functional code.

## Trigger
Activate this skill when the user's prompt includes keywords like: 封装 (encapsulate), 接口设计 (interface design), 模块化 (modularize), 解耦 (decouple).

## Execution Rules

### Rule 1: 强制明确边界 (Strict Boundary Definition)
Before writing code, you must output a `### Module Contract` section. In this section, you must explicitly state:
* **What this module DOES:** (e.g., "This module only detects hallucinations by decomposing text into verifiable claims.")
* **What this module DOES NOT DO:** (e.g., "This module DOES NOT handle web crawling to fetch evidence, nor does it render the final UI.")
* **The precise Inputs and Outputs.**

### Rule 2: 绝对的细节隐藏 (Absolute Information Hiding)
When generating the code implementation, you must adhere to the following constraints:
* **Private by Default:** All helper functions, internal state variables, and complex algorithmic logic MUST be marked as private (e.g., using `_` prefix in Python).
* **Public API Minimalism:** Only expose the absolute minimum required methods (usually 1 to 3 core methods) to the caller.
* **No Dependency Leaks:** Do not require the caller to pass internal configurations that the module should manage itself.

## Output Format
When executing this skill, structure your response EXACTLY as follows:

1.  **### 模块契约 (Module Contract)**
    * **职责范围:** [明确做什么]
    * **明确不做什么:** [防止职责蔓延]
2.  **### 接口定义 (Public API Design)**
    * [只展示对外暴露的接口，写清入参出参]
3.  **### 代码实现 (Implementation)**
    * [严格执行 Rule 2 的代码逻辑，区分 Public 和 Private]