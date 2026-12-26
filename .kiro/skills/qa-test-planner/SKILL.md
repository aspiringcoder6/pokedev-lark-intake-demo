---
name: qa-test-planner
description: Lập kế hoạch kiểm thử, test case, regression và báo cáo bug cho hồ sơ.
---

# Lập kế hoạch kiểm thử

- Bắt đầu từ yêu cầu FR và tiêu chí nghiệm thu. Liệt kê phạm vi, dữ liệu, môi trường, điều kiện bắt đầu/kết thúc và rủi ro.
- Viết test case với ID, yêu cầu tham chiếu, điều kiện trước, dữ liệu, thao tác và kết quả mong đợi. Bao phủ luồng chính, lỗi, giá trị biên, dữ liệu rỗng và phân quyền khi liên quan.
- Ưu tiên regression cho phần thay đổi và các luồng có thể bị ảnh hưởng. Phân biệt case dự kiến, case đã chạy và kết quả đã xác minh.
- Ghi `documents/test-plan.md`. Nếu cần bộ case hoặc báo cáo bug riêng, dùng `documents/test-cases.md` hoặc `documents/bug-report-<id>.md`. Dùng các mẫu bên dưới để viết trực tiếp, không chạy script sinh file.
- Chỉ dùng nguồn và tool đã cấp. Nếu chưa có bằng chứng thiết kế hay môi trường kiểm thử, ghi rõ phần chưa xác minh.

### Mẫu tham chiếu

- [Test case](references/test_case_templates.md)
- [Regression](references/regression_testing.md)
- [Báo cáo bug](references/bug_report_templates.md)
