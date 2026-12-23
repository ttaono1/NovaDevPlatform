"""
ai_platform 对 TestOps 核心业务域的防腐层（Anti-Corruption Layer）

所有读取/受控回写 `Defect`、`TestPlan`、`TestScenario`、`TestExecution`、`SelfHealingAttempt`、
`ExecutionSuite`、`ApiAsset`、`RequirementDocument` 的逻辑集中于此，保持 AI 核心引擎与业务表解耦。
"""
