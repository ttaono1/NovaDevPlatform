# Task Termination Responsiveness Enhancement

## Problem Statement

Currently, when a user clicks "Terminate" on an AI generation task, the termination signal is stored in the database (`status = TERMINATED`), but the actual task execution may not stop immediately:

- ✅ **Immediate termination scenarios**: 
  - Task is queuing/waiting for its turn
  - Task is between document processing iterations
  - Task is in the final commit phase (after recent fix)

- ❌ **Delayed termination scenario**:
  - Task is actively executing a long-running LLM API call (`await self.generator.generate_test_case()`)
  - In this case, termination detection happens **after** the current LLM call completes
  - This can result in a delay of **30-180 seconds** depending on the LLM response time

## User Review Required

> [!WARNING]
> **Design Decision Required: Termination Granularity**
>
> The following implementation options have different trade-offs between responsiveness and complexity. Please review and provide feedback on which approach best fits the use case.

## Proposed Options

### Option 1: Asyncio Task Cancellation (Recommended)

**Approach**: Wrap the LLM call in a cancellable asyncio task and periodically check for termination signals.

**Pros**:
- Most responsive (can cancel mid-LLM-call)
- Clean async pattern
- Minimal code changes

**Cons**:
- LLM API call will still complete on the server side (we just stop waiting for it)
- May leave orphaned API requests

**Implementation**:
- Store the background task handle when launching `process_task`
- When terminate is called, cancel the asyncio task
- Add `try/except asyncio.CancelledError` in `process_task`

---

### Option 2: LLM Timeout with Periodic Status Checks

**Approach**: Add a timeout wrapper around LLM calls that periodically checks the database for termination status.

**Pros**:
- Guarantees termination detection within a fixed interval (e.g., every 10 seconds)
- Explicit and predictable

**Cons**:
- Adds database polling overhead
- Still won't cancel the actual LLM API request
- Slightly more complex logic

**Implementation**:
- Wrap `generate_test_case()` with `asyncio.wait_for()` and a periodic check loop
- Check termination status every 5-10 seconds during the wait

---

### Option 3: Pass-Through Termination Flag (Minimal Change)

**Approach**: Accept current behavior but improve transparency.

**Pros**:
- No implementation changes needed
- Simple and predictable

**Cons**:
- Termination can still be delayed by 30-180 seconds
- User experience is suboptimal

**Implementation**:
- Document the current behavior
- Add UI feedback: "Terminating... (waiting for current generation to complete)"

## Recommended Approach

**Option 1 (Asyncio Task Cancellation)** is recommended because:
1. Provides the best user experience (near-immediate termination)
2. Aligns with Python's async/await patterns
3. Minimal code changes required
4. Works well with the existing background task architecture

## Implementation Plan (Option 1)

### 1. Modify `ai_generate.py` to Track Background Tasks

#### [MODIFY] [ai_generate.py](file:///media/tong/WinD/testproject/AI-TestOps/backend/app/api/v1/ai_generate.py)

- Store background task handles in a global dictionary: `active_tasks: Dict[UUID, asyncio.Task] = {}`
- When launching a background task, save the task handle
- When terminate is called, cancel the task if it exists

```python
active_tasks: Dict[uuid.UUID, asyncio.Task] = {}

@router.post("/records/{record_id}/control")
async def manage_batch_task(...):
    # ... existing code ...
    if action == "terminate":
        record.status = AITaskStatus.TERMINATED
        await db.commit()
        
        # Cancel the running task if it exists
        if record_id in active_tasks:
            active_tasks[record_id].cancel()
            logger.info(f"Cancelled running task {record_id}")
        
        return {"message": f"Task {action} successfully", "status": record.status}
```

---

### 2. Update `task_manager.py` to Handle Cancellation

#### [MODIFY] [task_manager.py](file:///media/tong/WinD/testproject/AI-TestOps/backend/app/services/ai/task_manager.py)

- Add `try/except asyncio.CancelledError` around the main processing loop
- Log cancellation events
- Ensure database session cleanup on cancellation

```python
async def process_task(self, record_id: uuid.UUID):
    """处理指定的生成任务"""
    try:
        # ... existing processing logic ...
    except asyncio.CancelledError:
        logger.info(f"Task {record_id} was cancelled via asyncio")
        # Ensure the status is correctly set
        async with self.db_factory() as db:
            record = await db.get(AICaseGenerationRecord, record_id)
            if record and record.status != AITaskStatus.TERMINATED:
                record.status = AITaskStatus.TERMINATED
                await db.commit()
        raise  # Re-raise to properly clean up the task
    except Exception as e:
        # ... existing error handling ...
```

---

### 3. Frontend Enhancement (Optional)

#### [MODIFY] [AIGenerate.vue](file:///media/tong/WinD/testproject/AI-TestOps/frontend/src/views/ai/AIGenerate.vue)

- Show immediate feedback when terminate is clicked
- Update UI to reflect termination status faster

## Verification Plan

### Automated Tests

1. **Test immediate termination during queuing**:
   - Start 3 tasks sequentially
   - Terminate the 2nd task while it's queuing
   - Verify it transitions to `TERMINATED` immediately

2. **Test mid-generation termination**:
   - Start a task with a large document (slow LLM call)
   - Terminate it 10 seconds after it starts
   - Verify it terminates within 1-2 seconds (not after LLM completes)

3. **Test resource cleanup**:
   - Verify that cancelled tasks don't leave database sessions open
   - Check that task handles are properly removed from `active_tasks`

### Manual Verification

1. Start a background generation task
2. Click "Terminate" while it's actively generating
3. Observe that:
   - Status changes to `TERMINATED` immediately
   - No new cases are added after termination
   - The task does not transition to `COMPLETED`
