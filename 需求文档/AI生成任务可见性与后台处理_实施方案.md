# AI Generation Granularity & Visibility Fix

Address issues where AI generation records are not appearing correctly and ensure one record is created per document.

## User Review Required

> [!IMPORTANT]
> Change the backend to create individual task records for each document instead of one record for a batch. This will change the response format of some endpoints.

## Proposed Changes

### Backend Refactor

#### [MODIFY] [ai_generate.py](file:///media/tong/WinD/testproject/AI-TestOps/backend/app/api/v1/ai_generate.py)
- **`create_generation_task`**: Loop through `document_ids` and create a unique `AICaseGenerationRecord` for each.
- **`stream_generate_document`**: 
    - Loop through `document_ids` and create records.
    - Yield a new `record_id` event when starting each document in the stream.
- **`accept_generation_results`**: Ensure it works correctly with the single-document records.

#### [MODIFY] [task_manager.py](file:///media/tong/WinD/testproject/AI-TestOps/backend/app/services/ai/task_manager.py)
- Ensure `process_task` correctly handles records with a single document. (Already mostly compatible but should be verified).

### Frontend Verification

#### [CHECK] [Generation History](file:///media/tong/WinD/testproject/AI-TestOps/frontend/src/views/ai/TestGeneration.vue)
- Verify if the history list displays all records.
- Check if clicking a record navigates to a detail view or opens a modal.

## Verification Plan

### Automated Tests
- `verify_split_records.py`: Trigger a multi-document generation and verify multiple records are created in the DB.
- `verify_streaming_split.py`: Check the SSE stream for multiple `record_id` events.

### Manual Verification
- Trigger generation from the UI and check the "Generation Records" page for individual items.
- Click "View Details" on a completed record.
