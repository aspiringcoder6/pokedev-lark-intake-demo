# Intake Desk

Demo tiếp nhận yêu cầu từ một nhóm Lark. Bot làm rõ yêu cầu trong thread rồi gửi bản tóm tắt hồ sơ và kế hoạch thực hiện. Dashboard hiển thị tin nguồn, hội thoại, các bước xử lý và trang HTML.

Repo đóng gói client Kiro ACP, giao diện và các mẫu phân tích dùng trong demo. Có thể chạy trực tiếp từ thư mục này.

Các util mới cho GitHub và workspace nằm trong package `utils/`:

```text
utils/
  github_auth.py      # GitHub App và token đọc/ghi
  repo_workspace.py   # main dùng chung, CodeGraph và workspace thread
```

Chạy util bằng `python -m utils.<module>` từ thư mục dự án. Các module cũ giữ nguyên vị trí ở gốc dự án.

## Chạy thử trên máy

Dùng Python 3.12 trở lên. Từ thư mục này, chạy:

```powershell
python app.py
```

Mở [dashboard](http://127.0.0.1:4317/), chọn **Gửi sự kiện thử → Điền ví dụ → Gửi yêu cầu**. Khi trạng thái chuyển sang **Có hồ sơ**, chọn **Mở hồ sơ** hoặc **Tải HTML**. Chế độ mặc định dùng dữ liệu mẫu và chạy offline. Tin tự nhập cho ra bản khung để thử luồng. Tin ví dụ có bộ yêu cầu, tiêu chí nghiệm thu và kế hoạch chi tiết.

## Thử bằng Kiro CLI

Cài Kiro CLI 3.x và đăng nhập bằng `kiro-cli login`. App tìm CLI trong `PATH` và thư mục cài mặc định trên Windows. Dùng `KIRO_CLI_PATH` để chỉ đường dẫn khác. `KIRO_CLI` từ bản demo cũ vẫn được hỗ trợ. Dừng phiên mô phỏng nếu đang chạy, rồi gửi một sự kiện thử trong chế độ Kiro trước khi kết nối Lark.

```powershell
python app.py --engine kiro
```

App dùng client ACP V3 để chạy `kiro-cli acp --agent-engine=v3`. App lưu mã phiên `intake-dossier` của mỗi yêu cầu Lark trong SQLite để nạp lại ở các lượt sau. Dashboard ghi một mốc khi app lưu mã phiên. Profile phục vụ phân tích văn bản, với các công cụ và MCP tắt. App kiểm tra JSON, mã yêu cầu và quan hệ phụ thuộc giữa các đầu việc rồi kết thúc lượt xử lý bằng trang HTML. Bản đề xuất ghi rõ giả định và câu hỏi cần xác nhận. [Tài liệu Kiro ACP](https://kiro.dev/docs/cli/acp/)

Nếu môi trường demo đã đặt `KIRO_API_KEY`, app dùng chế độ headless cho cách xác thực này. Với hồ sơ Lark, app đọc mã phiên từ `stream-json` và dùng `--resume-id` ở lượt kế tiếp. [Tài liệu xác thực Kiro headless](https://kiro.dev/docs/cli/headless/#authentication)

Chạy `python -m unittest` trong thư mục demo để kiểm tra ACP và vòng hỏi đáp Lark với các sự kiện thử.

## Chạy từ nhóm Lark

1. Tạo custom app riêng cho demo trong [Lark Developer Console](https://open.larksuite.com/app). Bật Bot, cấp quyền nhận tin @mention trong nhóm và gửi tin dưới danh nghĩa bot. Chỉ chạy một consumer cho app demo.
2. Cài SDK và sao chép cấu hình mẫu. Điền `LARK_APP_ID` và `LARK_APP_SECRET` vào `.env`. Giới hạn theo nhóm bằng `LARK_CHAT_ID` nếu cần. Dashboard hiển thị ID nhóm trong chi tiết sự kiện.

   ```powershell
   python -m venv .venv
   .\.venv\Scripts\python.exe -m pip install -r requirements.txt
   Copy-Item .env.example .env
   ```

3. Sau khi điền `.env`, kiểm tra cấu hình và khởi động [dashboard live](http://127.0.0.1:4319/).

   ```powershell
   .\.venv\Scripts\python.exe start_live.py --check
   .\.venv\Scripts\python.exe start_live.py
   ```

4. Trong Lark Developer Console, chọn **Receive events through long connection** và thêm event `im.message.receive_v1` trong **Events & Callbacks**. Phát hành phiên bản của bot và thêm bot vào nhóm đã cấu hình. [Thiết lập nhận và gửi sự kiện Lark](https://open.larksuite.com/document/uAjLw4CM/ukTMukTMukTM/event-subscription-guide/event-subscriptions/faq)
5. Trong nhóm, gửi `@TênBot /yeucau CLB cần một trang đăng ký lịch trực theo tuần...` để mở yêu cầu. Nêu đây là chức năng mới hay thay đổi chức năng hiện có và mô tả hiện trạng nếu liên quan.
6. Trả lời các câu làm rõ trong thread và @mention bot. Sau các vòng hỏi, bot đưa nội dung hồ sơ để bạn xác nhận bằng `/chot`. Nếu tin đầu đã đủ thông tin, workflow hiện tại chuyển thẳng sang phân tích và phương án.
7. Bot gửi các phương án thiết kế vào thread. @mention bot và gửi `/chon A` (hoặc B/C trong danh sách hiện tại) để lập kế hoạch. Bot trả tóm tắt và link HTML. Trả lời bằng nội dung bổ sung nếu cần điều chỉnh.

Mỗi yêu cầu chỉ thuộc một thread Lark, mỗi thread chỉ có một hồ sơ. Gửi `/yeucau` bằng tin mới ngoài thread để mở yêu cầu; lệnh này bên trong thread bị bỏ qua. Các tin bổ sung, `/chot` và `/chon` chỉ xử lý cho hồ sơ gắn với thread đó. App lưu liên kết theo nhóm và thread trong SQLite, giữ nguyên sau khi khởi động lại và bỏ qua tin có ID mâu thuẫn giữa các hồ sơ. Nội dung bổ sung vẫn được xem là điều chỉnh hồ sơ hiện tại; app không tự tách yêu cầu mới bằng AI.

### Các bước phân tích khi nhận từ Lark

- **Đặc tả.** Backend cung cấp skill của cả Spec Kit và OpenSpec, yêu cầu Kiro chọn nhánh theo căn cứ hội thoại: Spec Kit cho phạm vi mới độc lập, OpenSpec cho thay đổi hệ thống hiện có. Danh sách skill theo bước nằm trong [skill-steps.json](skill-steps.json).
- **Làm rõ.** `grill-me` chuyển tiếp sang dependency `grilling`; backend đưa cả hai vào prompt cùng các skill nghiệp vụ và điều tra lỗi. Lệnh xác nhận gắn với nội dung bot vừa gửi. Nếu người dùng bổ sung nội dung, app đánh giá lại yêu cầu.
- **Ảnh hưởng và phương án.** Hai lượt phân tích kỹ thuật và nghiệp vụ/kiểm thử chạy lần lượt, sau đó skill thiết kế đối chiếu kết quả để đề xuất phương án. App lưu phương án và lệnh lựa chọn trong SQLite, nên người dùng có thể trả lời sau khi app khởi động lại. ECC, AI4RE và ACE cũ không còn được nạp vào các lượt mới.
- **Kế hoạch.** Kiro nhận phương án đã chọn cùng skill chia task, `writing-plans`, `qa-test-planner` và skill rà soát kế hoạch. Backend kiểm tra mã FR, mã T, độ phủ và thứ tự phụ thuộc trước khi lưu HTML. Các bước cấu hình không tạo thêm lượt gọi model; chúng được gắn vào các lượt hiện có qua `bindings`.

### Skill local và chọn chủ động theo bước

Các package nằm trong `.kiro/skills/<name>/`, gồm 16 skill đã chọn và `grilling` được liệt kê trực tiếp cùng `grill-me` trong config. Các command Spec Kit được đóng gói thành skill riêng. Có thể sửa nội dung skill trực tiếp; lượt gọi tiếp theo sẽ đọc bản mới.

`skill-steps.json` có hai phần:

- `steps`: danh sách skill và instruction cho từng bước `clarify`, `specify`, `design`, `tasks`, `test_plan`, `review_plan`.
- `bindings`: gắn các lượt model hiện tại (`routing`, `specification`, `impact-code`, `impact-requirements`, `options`, `planning`) vào một hoặc nhiều bước trên.

Backend chọn skill **trước mỗi lần gọi**, nạp trực tiếp Markdown của các package đã chọn vào prompt và gắn các URI `skill://` tương ứng vào profile runtime. Khi resume session, lịch sử cũ vẫn còn; prompt mới chỉ định nhóm skill đang áp dụng. Thay đổi danh sách trong JSON có hiệu lực ở lượt tiếp theo, không cần sửa Python hay khởi động lại app.

Mỗi lần khởi động `app.py` (kể cả qua `start_live.py`), app tự tạo hoặc cập nhật `.kiro/agents/intake-dossier.json` theo config mới nhất. App đồng bộ danh sách skill, bỏ các skill đã gỡ khỏi config và giữ các thiết lập profile khác. Không cần chạy lệnh cấu hình riêng. Profile local dùng được ở lần mở phiên Kiro tiếp theo. App tự sinh profile riêng trong workspace của từng hồ sơ với resources của đúng lượt gọi. Demo vẫn dùng skill để phân tích và trả JSON; việc cài skill không tự cài CLI Spec Kit/OpenSpec hoặc bật thực thi native, sửa code, hook hay subagent.

Profile lập hồ sơ giữ công cụ tắt và nhận context CodeGraph. Sau khi có tài liệu, backend tạo profile triển khai và reviewer riêng: giới hạn repo được sửa theo allow list, lưu kết quả kiểm tra và điều phối commit/push/PR/merge.

### GitHub App và hai util token

Đặt `GITHUB_APP_ID`, `GITHUB_APP_CLIENT_ID`, `GITHUB_APP_PRIVATE_KEY_PATH` trong `.env`. PEM phải nằm ngoài repository, ví dụ `%LOCALAPPDATA%\pokedev-lark-intake-demo\secrets\github-app.pem`. `.env` và `*.pem` được ignore. Với nhiều installation, đặt thêm `GITHUB_INSTALLATION_ID`; khi chỉ có một installation, backend tự tìm ID.

`utils/github_auth.py` cung cấp `create_read_token(app)` và `create_write_token(app)`. Hai util yêu cầu subset `contents: read` hoặc `contents: write`; GitHub write bao gồm read. Token được cache trong bộ nhớ, cấp lại trước khi hết hạn. Luồng phân tích chỉ nhận token đọc qua biến môi trường `GITHUB_TOKEN` của tiến trình Kiro; PEM ở backend. Token không nằm trong prompt, URL Git, database hoặc manifest workspace.

Có thể kiểm tra hai util bằng các lệnh dưới đây; mặc định chỉ in quyền và thời hạn, không in token:

```powershell
.\.venv\Scripts\python.exe -m utils.github_auth read
.\.venv\Scripts\python.exe -m utils.github_auth write
```

Nếu cần xuất token để dùng riêng, thêm `--output .env.github-read` hoặc `--output .env.github-write`. Util chỉ tạo file mới và không ghi đè `.env` đang có.

Hai util token đọc/ghi hiện có giữ nguyên. Backend giữ token contents:write và pull_requests:write theo từng repo trong allow list để push, tạo và merge PR. Kiro nhận token đọc và sửa code trong workspace thread. `GITHUB_REPOSITORIES` bên dưới chọn repo được cache, không thu hẹp quyền token.

### Bàn giao kết quả agent qua một tool MCP

Trong luồng Lark, backend cung cấp đúng một tool: `intake/report_decision(lark_thread_id, decision)`. `decision` chứa object theo mẫu của bước đang chạy: chọn repo, routing, specification/câu hỏi làm rõ, hai báo cáo ảnh hưởng, phương án, plan tổng thể, plan task, triển khai/sửa task và review task/PR. Backend đăng ký lượt gọi vào bảng `agent_invocations` trước khi gọi Kiro, gồm hồ sơ, thread, bước, task/lượt review và trạng thái. Agent không truyền bước và không quyết định bước tiếp theo.

Tool kiểm tra thread theo lượt được cấp, validate dữ liệu theo bước lưu trong DB rồi lưu quyết định. Payload sai được trả lỗi để agent sửa và gọi lại. Gửi lại cùng quyết định trong lượt đó không ghi thêm; gửi quyết định khác sau khi đã nhận bị từ chối. Các thread có kênh riêng và xử lý song song. Hết lượt, kênh bị đóng. Chỉ kết quả tool được chấp nhận mới dùng để tiếp tục workflow; văn bản trả lời cuối của Kiro không được dùng thay thế. Nếu agent kết thúc mà chưa gọi tool hợp lệ thì bước thất bại. Giao thức này dùng cho cả ACP và headless; chế độ mô phỏng không có thread Lark vẫn dùng đầu ra JSON cũ.

Backend chạy listener localhost trong thời gian gọi agent, MCP adapter stdio nằm ở `utils/agent_decision_mcp.py`. URL và khóa của lượt gọi được truyền qua môi trường tiến trình; profile chỉ chứa tên biến, không lưu khóa vào file. `/chot` và approve từ người dùng vẫn do backend nhận từ Lark và kiểm tra người tạo hồ sơ.

### Đánh giá sau plan: có nên triển khai ngay

Trước plan chi tiết task, bước `implementation_readiness` đọc specification, plan tổng thể, đánh giá trước đó và codebase để nhận xét riêng domain và tech. Domain liệt kê các feature, độ gắn kết của phạm vi và feature nền cần làm trước; tech liệt kê thành phần, API/dữ liệu/tích hợp và phụ thuộc kỹ thuật. Không dùng số task như số feature và không có ngưỡng số lượng cố định.

Kết quả đi qua cùng tool `report_decision`, gồm `domain` và `tech`, mỗi phần có `implement_now`, `reason`, `scope`, `prerequisites`. Backend chỉ chuyển sang plan task khi cả hai đồng ý và không còn prerequisite. Nếu một bên đề xuất chưa làm ngay, xuất hồ sơ/plan cùng đánh giá trong HTML và thông báo Lark; lưu outcome `deferred`, không sửa code hoặc tạo PR. Kết quả được lưu để không đánh giá lại khi tiếp tục cùng lượt. Hồ sơ đã bắt đầu các task tiếp tục từ task đang dở.

### Main dùng chung, CodeGraph và workspace Lark

Khi có cấu hình GitHub App và chạy Lark, backend bật luồng repository. Cài dependency Python và CodeGraph local:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
npm.cmd install --prefix .runtime/codegraph @colbymchenry/codegraph@1.6.7 --no-audit --no-fund
```

Mặc định app phát hiện repo có thể truy cập bằng installation. Có thể đặt `GITHUB_REPOSITORIES=owner/repo1,owner/repo2` để chọn các repo cần duy trì. Các repo dùng nhánh `main`; repo không có nhánh này sẽ báo lỗi. CodeGraph được tìm trong `PATH`, `CODEGRAPH_CLI_PATH` hoặc bản npm local ở trên.

Luồng đầu thread: nhận `/yeucau` → nếu chưa có `thread_id`, gửi tin nhận yêu cầu để lấy ID → cập nhật các main và đồng bộ CodeGraph → Kiro chọn repo từ mô tả và bằng chứng graph → copy repo local và index sang workspace thread. Bản copy không clone/fetch từ remote. Mỗi repo main có khóa riêng để việc cập nhật, truy vấn graph và copy không chồng lên nhau. Backend truy vấn lại graph trong workspace theo nội dung yêu cầu/hồ sơ ở các bước phân tích.

```text
.runtime/repos/
  main/<owner>/<repo>/                         # bản main theo dõi remote
  threads/<chat_id>/<thread_id>/
    workspace.json                            # repo đã chọn và commit đã copy
    repos/<owner>/<repo>/                      # bản copy riêng, dùng lại ở các lượt sau
```

Có thể đổi thư mục gốc bằng `REPOSITORY_ROOT`. Main chỉ được cập nhật ở lần chuẩn bị đầu thread, không cập nhật lại vì mỗi lần @bot. Workspace giữ phiên bản đã copy; index được sao lưu qua SQLite backup, không copy thô database đang mở. Nếu cần chuẩn bị main/index trước khi nhận yêu cầu, chạy `python -m utils.repo_workspace` trong môi trường đã cấu hình.

### Link HTML trong Lark

Bot kèm link HTML theo cổng dashboard đang chạy. Link local mở được trên máy chạy demo.

Để người nhận mở hồ sơ từ máy khác, đặt `PUBLIC_BASE_URL` thành origin HTTPS mà họ truy cập được. Trỏ reverse proxy của origin đó tới `127.0.0.1:4318` rồi khởi động lại app. Cổng này phục vụ đường dẫn `/reports/<id>.html`. Dashboard live và API dùng cổng `4319` khi chạy `start_live.py`.

Người có link có thể đọc hồ sơ demo. Dùng tin nhắn thử nếu phục vụ hồ sơ qua một địa chỉ công khai. Có thể tải file HTML để xem độc lập với app.

### Admin: quyền theo người yêu cầu Lark

Người dùng gửi tin nhắn `@bot /ghidanh` trong nhóm Lark để ghi danh vào Admin. Lệnh này chỉ lưu danh tính, không tạo hồ sơ, không gọi Kiro và không chuẩn bị repo/workspace. Gửi lại lệnh cập nhật tên mà không xóa quyền đã lưu. User đã mở yêu cầu trước đó vẫn xuất hiện như trước.

App dùng `open_id` gọi API Contact lấy tên Lark, hiển thị tên cùng Open ID trên Admin. Cần bật quyền lấy thông tin cơ bản người dùng (`contact:user.base:readonly`) và cấp phạm vi truy cập Contact phù hợp trong Lark Developer Console theo yêu cầu API Get user. Nếu chưa có quyền hoặc Lark không trả tên, vẫn ghi danh bằng Open ID; sau khi cấp quyền có thể gửi lại `/ghidanh` để cập nhật tên.

Nút **Admin** trên dashboard mở `/admin`. Trang này quản lý **allow list repo được ghi** cho từng người dùng. Tự nhập `owner/repo` hoặc chọn project từ danh sách gợi ý, thêm/bỏ repo rồi lưu. Quyền đọc luôn có toàn bộ repo; danh sách trống chỉ có nghĩa là chưa cấp quyền ghi repo nào. Backend dùng allow list để giới hạn repo agent được sửa và repo được commit/push/merge. Kiểm tra lại quyền trước các thao tác ghi. Không dùng allow list này để giới hạn quyền đọc.

Đăng nhập Admin bằng tài khoản cố định trong `.env`, có thể khai báo nhiều tài khoản:

```dotenv
ADMIN_ACCOUNTS=[{"taikhoan":"admin","matkhau":"thay-mat-khau"},{"taikhoan":"admin2","matkhau":"thay-mat-khau-khac"}]
```

Khởi động lại app sau khi sửa danh sách. Không cấu hình tài khoản thì không thể truy cập Admin. Trang Admin và các API xem/sửa quyền yêu cầu phiên đăng nhập; cookie có `HttpOnly`, `SameSite=Strict`. Phiên hết hạn sau 8 giờ, bị hủy khi đăng xuất hoặc khởi động lại app. Các tài khoản đều quản trị cùng trang quyền; dashboard thông thường vẫn mở như trước.

Khi nhận yêu cầu Lark mới, app lưu người gửi theo `tenant_key` và `sender_id.open_id`. Admin hiển thị ID người đã mở yêu cầu, số yêu cầu và allow list quyền ghi đã lưu; reply trong thread ghi nhận người trả lời riêng, không đổi người mở yêu cầu. Những hồ sơ cũ chưa lưu danh tính không được tự gán cho người khác. Danh sách repo lấy từ cấu hình GitHub hiện có; trang Admin cùng phạm vi localhost với dashboard và không được phục vụ qua listener chỉ dành cho HTML báo cáo.

## Vòng đời dữ liệu

`start_live.py` lưu sự kiện, hội thoại và hàng đợi trong `.runtime/intake-live.sqlite3`. Chế độ mô phỏng dùng `.runtime/intake.sqlite3`. Event ID và message ID chống xử lý lại cùng một tin. App tiếp tục hỏi đáp sau khi khởi động lại với cùng database. Hồ sơ cập nhật vẫn dùng cùng đường dẫn HTML. Nếu app dừng khi đang gửi, dashboard ghi nhận kết quả chưa xác nhận để đối chiếu với thread Lark.

Mặc định có 4 worker (`INTAKE_WORKERS` hoặc `app.py --workers`). Các thread khác nhau được xử lý đồng thời; mỗi hồ sơ/thread chỉ có một lượt đang chạy. Tin đến giữa lượt được lưu chờ, không mở thêm lượt Kiro chạy chồng. Tin nhận yêu cầu, câu hỏi và kết quả được gửi tuần tự trong cùng thread.

Schema vẫn có 5 bảng: `requests`, `steps`, `lark_turns`, `lark_skill_gates`, `kiro_sessions`. `requests.workflow_json` lưu bước và kết quả để tiếp tục, mốc input đã dùng và cache kết quả model hợp lệ. `processed_sequence`, `claimed_sequence` và `in_flight` quản lý tin chờ và lượt đang chạy. Các đầu vào giữ nguyên: mở yêu cầu, trả lời câu hỏi, `/chot`, `/chon A`, chỉnh nội dung tại điểm chờ hoặc sau báo cáo. Chỉnh hồ sơ sử dụng nội dung đã có và nhánh đã chọn để rà lại hồ sơ; kết quả phân tích/phương án/kế hoạch sau đó được tạo lại từ hồ sơ đã xác nhận. Không thêm luồng chat hoặc lệnh hỏi tiến độ.

Để chạy lại một yêu cầu đang ở trạng thái **Lỗi**, dừng demo rồi chạy `python start_live.py --retry <request-id>` trong môi trường đã cấu hình. Lượt phân tích bị gián đoạn được khôi phục khi khởi động lại bình thường.

### Sau plan: triển khai, review và merge

Hồ sơ Lark mới khi chạy với GitHub được đánh dấu `pipeline_version: 2`. Không tự triển khai lại các hồ sơ cũ chỉ vì app khởi động lại hoặc có người mention. Trước khi chạy, thêm các repo được ghi vào allow list của người tạo hồ sơ ở Admin.

Luồng: plan tổng thể → plan chi tiết từng task và đánh giá cần approve → triển khai tuần tự → reviewer độc lập → commit → push nhánh `pokedev/<request-id>` → tạo/đánh giá PR → approve nếu cần → merge. Một hồ sơ có thể có PR ở nhiều repo. Main dùng chung chỉ để cập nhật và copy; sửa code trong workspace của thread.

Mỗi task có tối đa **3 lượt review tổng cộng**, bao gồm lần đầu. Findings và kết quả kiểm tra được đưa lại cho implementer ở lượt sửa. Hết 3 lượt vẫn chưa đạt thì dừng, thông báo lỗi, không tạo hoặc merge PR. Kết quả review tổng thể PR chưa đạt cũng chặn merge. Các lệnh kiểm tra chạy local theo plan; **không cần cấu hình CI/CD**, không gọi Checks/Commit statuses hoặc chờ pipeline.

Cờ cần approve lấy từ plan task và được đối chiếu lại với file đã sửa: thay đổi liên quan auth/security/permission/migration/SQL hoặc `.github/` cần người tạo hồ sơ approve. Chỉ `/chot` trong đúng thread, đúng người tạo hồ sơ, đúng điểm chờ mới được nhận. Backend đối chiếu HEAD của PR và gửi SHA đó khi merge; PR bị sửa commit sau review không tự merge.

Checkpoint lưu trong `requests.workflow_json.execution`: plan task, lượt sửa/review, kết quả kiểm tra, commit, PR, approval và session riêng theo vai trò/task/lượt. Tiếp tục từ phần đã lưu khi app khởi động lại; không chạy lại task đã đạt hoặc tạo lại PR đã có. Các PR merge lần lượt và lưu kết quả từng repo để đối chiếu nếu một repo gặp lỗi.

HTML được lưu tại `documents/<request-id>.html` trong workspace và trong SQLite, phục vụ qua `/reports/<request-id>.html`. Tin tiến độ được xếp vào outbox hiện có, giữ thứ tự theo thread; luồng gửi Lark riêng tiếp tục gửi tiến độ ngay cả khi toàn bộ worker triển khai đang bận.
