---
name: openspec-continue-change
description: Hoàn thiện tài liệu thay đổi theo yêu cầu của step hiện tại.
license: MIT
metadata:
  author: openspec
  version: "1.0"
---

# Hoàn thiện tài liệu thay đổi

- Đối chiếu proposal, spec, thiết kế và task đã có trong `documents/` với dữ liệu đầu vào. Chỉ hoàn thiện phần được bước hiện tại giao.
- Đặc tả mô tả requirement và scenario thêm, sửa hoặc bỏ. Thiết kế giải thích giao diện, dữ liệu, lựa chọn kỹ thuật và phương án kiểm chứng. Task giữ thứ tự phụ thuộc và có đầu ra rõ.
- Dùng `documents/proposal.md`, `documents/spec.md`, `documents/design.md` và `documents/tasks.md` tương ứng. Capability cần tài liệu riêng thì ghi dưới `documents/specs/<capability>/spec.md`.
- Nêu thông tin còn thiếu trong mẫu bàn giao. Không chạy OpenSpec CLI, hook, lệnh đồng bộ spec hay archive.
