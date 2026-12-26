---
name: grilling
description: Tìm nhóm quyết định cần làm rõ và đề xuất phương án cho người dùng.
---

# Làm rõ theo từng vòng

- Dựng cây quyết định. Mỗi vòng chỉ hỏi các quyết định đã đủ tiền đề. Câu hỏi phụ thuộc vào câu còn mở sẽ ở vòng sau.
- Tự tra dữ kiện trong phạm vi công cụ được cấp. Chỉ hỏi người dùng về thông tin không thể xác minh hoặc phương án họ phải chọn.
- Mỗi câu gồm tiêu đề, câu hỏi và đề xuất có lý do. Khi có phản hồi mới, đánh dấu quyết định đã xác nhận, tính lại nhóm câu hỏi và cập nhật đặc tả nếu có.
- Ghi quyết định hoặc ghi chú cần giữ trong `documents/`. Bàn giao nhóm câu hỏi theo đúng schema của bước. Orchestrator gửi và nhận phản hồi, điều phối việc chờ tiếp.
