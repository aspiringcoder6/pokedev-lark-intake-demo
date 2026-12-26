---
name: speckit-clarify
description: Làm rõ điểm mơ hồ của đặc tả theo Spec Kit.
---

# Làm rõ đặc tả

1. Rà phạm vi, vai trò, dữ liệu, chuyển trạng thái, lỗi, ràng buộc và tiêu chí nghiệm thu. Ưu tiên câu hỏi có thể thay đổi phạm vi hoặc cách kiểm chứng.
2. Dùng dữ kiện từ hội thoại và code đã đọc để loại các câu hỏi có thể tự giải đáp. Nếu cần người dùng quyết định, đưa câu hỏi và một phương án gợi ý theo mẫu của bước hiện tại để orchestrator gửi trên Lark.
3. Sau khi người dùng trả lời, đối chiếu các phần phụ thuộc và cập nhật `documents/spec.md` nếu đặc tả đã có. Nếu cần cập nhật checklist của hồ sơ, dùng `documents/spec-checklist.md`. Giữ lại những điểm chưa chốt.
4. Bàn giao qua hợp đồng của bước. Không chạy hook hay cập nhật spec trong checkout.
