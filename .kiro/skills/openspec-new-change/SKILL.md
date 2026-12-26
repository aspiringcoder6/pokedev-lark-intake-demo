---
name: openspec-new-change
description: Phác thảo đề xuất thay đổi hệ thống hiện hữu theo cách tiếp cận OpenSpec.
license: MIT
metadata:
  author: openspec
  version: "1.0"
---

# Đề xuất thay đổi

- Xác định lý do thay đổi, hành vi hiện tại có căn cứ, hành vi mong muốn, phạm vi và phần ngoài phạm vi. Nêu capability mới hoặc thay đổi và các repo, API, dữ liệu bị ảnh hưởng khi xác định được.
- Ghi proposal nếu bước yêu cầu vào `documents/proposal.md`. Đặc tả đã đủ căn cứ lưu tại `documents/spec.md`; cấu trúc dựa vào requirement và các scenario nghiệm thu, phân biệt hành vi thêm, sửa và bỏ.
- Dùng tài liệu hiện hữu làm dữ liệu tham chiếu. Orchestrator quản lý tiến trình và câu hỏi người dùng. Không chạy OpenSpec CLI, tạo scaffold, ghi vào store hoặc đăng ký change native.
