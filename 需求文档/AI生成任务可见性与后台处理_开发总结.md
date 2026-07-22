# Walkthrough: Fixing AI Task Visibility & Background Processing

We have resolved the issues where AI generation tasks were not appearing in the history and were failing in the background.

## Key Fixes

### 1. Unified Record Visibility
Previously, AI generation records were strictly filtered by the current `project_id`. If a task was created without a project association, it became invisible.
- **Backend**: Updated `list_generation_records` to include records where `project_id IS NULL` by default. This ensures "Global" tasks are always visible.
- **Frontend**: Removed the guard that prevented data fetching when no project was active.

### 2. Automatic Status Tracking
To prevent the user from needing to manually refresh, we've implemented automatic polling.
- **Polling**: The generation records list now auto-refreshes every 5 seconds if there are active tasks (`queuing` or `in_progress`).

### 3. Binary Document Support
A major cause of background task failures was the attempt to read binary files (like `.docx` or `.pdf`) as plain text.
- **Robust Loading**: Integrated `DocumentLoader` into the background manager, enabling it to correctly extract text from Word, PDF, and Markdown files before sending them to the AI.

### 4. Reliable Error Reporting
We've improved how errors are captured and displayed.
- **Mutation Detection**: Fixed a logic bug that prevented error messages from being saved to the database.
- **UI Expiry**: Added error tooltips in the records list to provide immediate feedback on failed tasks.

### 5. Task Queue Cleanup
We've cleared the backlog of tasks that were stuck in the "In Progress" state due to previous system restarts.

## Verification Results

- [x] **Success**: Manual trigger of AI generation for a Word document completed successfully.
- [x] **Success**: Discovery of project-less tasks in the universal history list.
- [x] **Success**: Automatic UI refresh observed when background tasks change state.
