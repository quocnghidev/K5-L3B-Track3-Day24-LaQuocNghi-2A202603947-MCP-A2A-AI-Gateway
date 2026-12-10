# Báo cáo Day 24 · Track 3 · La Quoc Nghi · 2A202603947

Fork: https://github.com/quocnghidev/K5-L3B-Track3-Day24-LaQuocNghi-2A202603947-MCP-A2A-AI-Gateway

## 0. Dự đoán (viết và commit TRƯỚC khi chạy thí nghiệm)

Commit dự đoán: <điền mã commit>

| Điều kiện | Dự đoán `retries` | Dự đoán `fallback_cases` | Vì sao |
|---|---|---|---|
| `fault=0` | `0` | `0` | Server không tiêm lỗi 503 ($p=0$), mọi lời gọi MCP (~352 requests/100 case) thành công ngay ở lần thử đầu tiên (`attempt=1`), không kích hoạt retry hay fallback. |
| `fault=0.05` | `~18` (15–22) | `0` (hiếm khi 1) | Với $N \approx 352$ lời gọi logic và `RetryPolicy(max_attempts=3)` (tối đa 2 lần retry mỗi lời gọi), số retry kỳ vọng là $N(p + p^2) = 352 \times (0.05 + 0.0025) \approx 18.5$. Xác suất lỗi cả 3 lần liên tiếp là $p^3 = 0.000125$, kỳ vọng $352 \times 0.000125 \approx 0.044 \ll 1$, nên retry che được gần như toàn bộ lỗi. |
| `fault=0.2` | `~84` (75–95) | `~3` (2–4) | Với $p=0.2$ và `max_attempts=3`, số retry kỳ vọng mỗi lời gọi là $p + p^2 = 0.24$, tổng kỳ vọng khoảng $352 \times 0.24 \approx 84.5$ (có thể thấp hơn nhẹ nếu có case fallback sớm). Xác suất hết 3 lần thử là $p^3 = 0.008$, kỳ vọng $352 \times 0.008 \approx 2.82$ lời gọi thất bại, dẫn tới khoảng 2–4 case rơi vào fallback `insufficient_evidence`. |

Sau khi chạy: dự đoán nào sai, sai vì cơ chế gì?

<điền đối chiếu>

## 1. Thí nghiệm độ bền

Số lấy từ `results/runs.csv` (cột `note`, `requests`, `server_calls`, `retries`, `failures`,
`fallback_cases`).

| `note` | `workflow_sha` | `requests` | `server_calls` | `retries` | `failures` | `fallback_cases` |
|---|---|---|---|---|---|---|
| `fault=0` | <điền> | <điền> | <điền> | <điền> | <điền> | <điền> |
| `fault=0.05` | <điền> | <điền> | <điền> | <điền> | <điền> | <điền> |
| `fault=0.2` | <điền> | <điền> | <điền> | <điền> | <điền> | <điền> |

Giải thích bằng số (nêu metric và điều kiện cho mọi so sánh):

- Retry che được lỗi tới mức `fault` nào? <điền>
- Vì sao `server_calls` lớn hơn `requests` khi có lỗi, và lớn hơn bao nhiêu? <điền>
- Case nào bị fallback ở `fault=0.2`, và điều đó ảnh hưởng gì tới kết luận của case? <điền>

## 2. Naive so với resilient (`day24 simulate`)

<điền bảng kết quả `day24 simulate`>

Một kịch bản naive crash hoặc gọi trùng, và cơ chế nào trong `resilience.py` sửa nó: <điền>

## 3. Phân tích 3 case

Mỗi case: lời khách nói gì, agent nào gọi tool nào, `evidence_ref` nào, kết luận và confidence.

### 3.1 Một case `insufficient_evidence`

<điền case_id và phân tích>

### 3.2 Một case có `data_conflicts`

<điền case_id và phân tích>

### 3.3 Một case bạn làm sai hoặc không chắc

<điền case_id, vì sao sai hoặc không chắc, sẽ sửa thế nào>

## 4. Giới hạn

Bài là **mô phỏng**. Với mỗi phần, nêu một hệ quả cụ thể cho kết luận của bạn:

| Phần mô phỏng | Hệ quả cho kết luận |
|---|---|
| Dữ liệu theo cấu trúc Olist, có tình huống được tiêm thêm | <điền> |
| Lời khiếu nại sinh từ mẫu câu | <điền> |
| Gateway chạy local, lỗi tiêm ngẫu nhiên theo `--fault-rate` | <điền> |
| Chấm bằng scorer so với đáp án có sẵn | <điền> |

## 5. Ghi nhận hỗ trợ

AI đã dùng (công cụ, cho phần nào), tài liệu đã đọc, người đã trao đổi:

<điền>

## 6. Bonus (nếu làm)

<điền: bài nào, thư mục `advanced/...`, cách chạy, ảnh chụp hoặc GIF, test>
