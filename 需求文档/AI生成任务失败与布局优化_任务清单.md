# RecordDetails 页面功能增强

- [x] 后端：新增全部采纳端点 + 修改部分采纳端点
- [ ] Investigate Background Manual Task Failure
    - [/] Analyze why task `8f11149c` generated 0 cases
    - [ ] Trigger new manual task and check debug logs in `backend.log`
    - [ ] Verify `TestCaseGenerator.parse_response` logic for Deepseek-V3 output
    - [ ] Fix any parsing or processing issues
- [x] API 客户端：新增 `acceptAllResults` 方法
- [x] RecordDetails.vue：序号、编辑对比、保留/弃用、全部+部分采纳
- [x] GenerationRecords.vue：更新一键采纳提示文案 + tooltip
- [x] 用户验证
