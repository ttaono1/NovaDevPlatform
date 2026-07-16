# Debugging AI Generation 500 Error and Fixing Layout

This document summarizes the changes made to resolve the "Internal Server Error" during AI generation and fix the layout issue in the Document Manager.

## 1. AI Generation 500 Error Fix

### Problem
When using the "Manual Input + Task Background Mode" for AI generation, the backend returned a `500 Internal Server Error`.
- **Root Cause**: The `create_generation_task` function returned `None` when the `document_ids` list was empty (which is the case for manual input). This triggered a `ResponseValidationError` in FastAPI because the response model expected a valid `AICaseGenerationRecordRead` object.

### Solution
Modified `backend/app/api/v1/ai_generate.py` and `backend/app/services/ai/task_manager.py` to support manual input as a first-class citizen in the task generation flow.

#### Changes
- **`backend/app/api/v1/ai_generate.py`**:
    - Updated `create_generation_task` to create an `AICaseGenerationRecord` even when `document_ids` is empty, provided the mode is "manual".
    - This ensures a valid record is returned to the frontend.

- **`backend/app/services/ai/task_manager.py`**:
    - Updated `process_task` to handle records with empty `document_ids`.
    - Introduced a virtual document placeholder (`__manual__`) that triggers generation from `extra_config["requirement_text"]` instead of loading a file.

### Verification
- **Reproduction Script**: Created `reproduce_top_level_500.py` to simulate the failure scenario.
- **Before Fix**: The script returned `500 Internal Server Error`.
- **After Fix**: The script returned `200 OK` with a valid task record.
- **Regression Testing**: Verified that document-based generation still works correctly using `reproduce_500.py`.

## 2. Document Manager Layout Fix

### Problem
The Document Manager table had layout issues where the vertical scrollbar was behaving inconsistently or missing.

### Solution
Updated `frontend/src/views/ai/DocumentManager.vue` to set a fixed height calculation for the table's scroll area.

#### Changes
- **`frontend/src/views/ai/DocumentManager.vue`**:
    - Modified `tableScroll` to `{ x: 1200, y: 'calc(100vh - 360px)' }`.

## 3. Investigating Failed Manual Task (ed8e6b3a-ba90-4d4f-892d-aa9b35d9d6c2)

### Problem
A specific manual task failed to generate content. The investigation revealed that `case_count` was 0 and status was `terminated`.
- **Root Cause**: The frontend (`AIGenerate.vue`) was sending `requirement_text` at the top level of the request payload, but the backend expected it within `extra_config` (since `AICaseGenerationRecordCreate` schema does not support arbitrary top-level fields). As a result, the backend received an empty text, leading to empty generation.

### Solution
Updated `frontend/src/views/ai/AIGenerate.vue` to correctly nest `requirement_text` inside the `extra_config` object when submitting the generation request.
- **Note**: The specific failed task cannot be recovered as the input text was never saved to the database. The user needs to resubmit the task.

## Next Steps
- The fixes are deployed to the local environment and verified.
- The backend is running with the latest changes.
