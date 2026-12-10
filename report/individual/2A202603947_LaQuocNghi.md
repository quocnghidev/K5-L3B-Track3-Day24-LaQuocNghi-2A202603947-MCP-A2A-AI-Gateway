# Báo cáo Day 24 · Track 3 · Lã Quốc Nghị · 2A202603947

Fork: https://github.com/quocnghidev/K5-L3B-Track3-Day24-LaQuocNghi-2A202603947-MCP-A2A-AI-Gateway

## 0. Dự đoán (viết và commit TRƯỚC khi chạy thí nghiệm)

Commit dự đoán: `a2f41e4`

| Điều kiện | Dự đoán `retries` | Dự đoán `fallback_cases` | Vì sao |
|---|---|---|---|
| `fault=0` | `0` | `0` | Server không tiêm lỗi 503 ($p=0$), mọi lời gọi MCP (~352 requests/100 case) thành công ngay ở lần thử đầu tiên (`attempt=1`), không kích hoạt retry hay fallback. |
| `fault=0.05` | `~18` (15–22) | `0` (hiếm khi 1) | Với $N \approx 352$ lời gọi logic và `RetryPolicy(max_attempts=3)` (tối đa 2 lần retry mỗi lời gọi), số retry kỳ vọng là $N(p + p^2) = 352 \times (0.05 + 0.0025) \approx 18.5$. Xác suất lỗi cả 3 lần liên tiếp là $p^3 = 0.000125$, kỳ vọng $352 \times 0.000125 \approx 0.044 \ll 1$, nên retry che được gần như toàn bộ lỗi. |
| `fault=0.2` | `~84` (75–95) | `~3` (2–4) | Với $p=0.2$ và `max_attempts=3`, số retry kỳ vọng mỗi lời gọi là $p + p^2 = 0.24$, tổng kỳ vọng khoảng $352 \times 0.24 \approx 84.5$ (có thể thấp hơn nhẹ nếu có case fallback sớm). Xác suất hết 3 lần thử là $p^3 = 0.008$, kỳ vọng $352 \times 0.008 \approx 2.82$ lời gọi thất bại, dẫn tới khoảng 2–4 case rơi vào fallback `insufficient_evidence`. |

Sau khi chạy: dự đoán nào sai, sai vì cơ chế gì?

- Ở `fault=0`: thực tế `retries=0`, `fallback_cases=0`, khớp hoàn toàn với dự đoán (`0`, `0`).
- Ở `fault=0.05`: thực tế `retries=21`, `fallback_cases=0`, nằm đúng trong khoảng dự đoán (`15–22`, `0`).
- Ở `fault=0.2`: thực tế `retries=78`, `fallback_cases=3`, nằm đúng trong khoảng dự đoán (`75–95`, `2–4`). `retries` thực tế (`78`) thấp hơn nhẹ mức trung bình lý thuyết (`84.5`) vì: (1) có 3 case rơi vào fallback sớm (`L3A_MOCK_043` lỗi ngay ở `get_order`, `L3A_MOCK_025` và `L3A_MOCK_048` lỗi ở `get_order_items`) khiến tổng `requests` giảm từ `352` (ở `fault=0`) xuống `347` (ở `fault=0.2`), và (2) dao động ngẫu nhiên của phân phối nhị thức với $p=0.2$.

## 1. Thí nghiệm độ bền

Số lấy từ `results/runs.csv` (cột `note`, `requests`, `server_calls`, `retries`, `failures`,
`fallback_cases`).

| `note` | `workflow_sha` | `requests` | `server_calls` | `retries` | `failures` | `fallback_cases` |
|---|---|---|---|---|---|---|
| `fault=0` | `7bc77291c304` | `352` | `352` | `0` | `0` | `0` |
| `fault=0.05` | `7bc77291c304` | `352` | `373` | `21` | `0` | `0` |
| `fault=0.2` | `7bc77291c304` | `347` | `425` | `78` | `3` | `3` |

*(Lần chạy cuối cùng để chấm điểm `note="final"` trên server không lỗi: `requests=352`, `server_calls=352`, `retries=0`, `failures=0`, `fallback_cases=0`.)*

Giải thích bằng số (nêu metric và điều kiện cho mọi so sánh):

- **Retry che được lỗi tới mức `fault` nào?** Với `RetryPolicy(max_attempts=3)`, ở điều kiện `fault=0.05`, retry che được **100% lỗi** (`retries=21`, `failures=0`, `fallback_cases=0` trên `352` requests). Khi tăng lên `fault=0.2`, tỷ lệ lỗi vượt quá ngưỡng chịu đựng của 3 lần thử (`p^3 = 0.008`), dẫn đến `failures=3` và `fallback_cases=3` dù đã thực hiện `retries=78` lần.
- **Vì sao `server_calls` lớn hơn `requests` khi có lỗi, và lớn hơn bao nhiêu?** Vì mỗi lần retry là một lần gọi mới thực sự tới MCP server (`server_calls += 1`), trong khi `requests` chỉ đếm số lời gọi logic từ agent. Do `solve_case()` không gọi trùng `(case_id, tool, args)` (`cache_hits=0`), ta có đẳng thức `server_calls = requests + retries`: ở `fault=0` chênh lệch là `0` (`352 - 352`); ở `fault=0.05` lớn hơn `21` lần (`373 - 352 = +5.97%`); ở `fault=0.2` lớn hơn `78` lần (`425 - 347 = +22.48%`).
- **Case nào bị fallback ở `fault=0.2`, và điều đó ảnh hưởng gì tới kết luận của case?** Ở `fault=0.2`, 3 case bị fallback là:
  - `L3A_MOCK_043` (lỗi 503 liên tiếp 3 lần ở `get_order`): kết luận sạch ở `fault=0` là `unavailable_order_paid` (`action_required`, hoàn `61.19 BRL`, confidence `0.95`), nhưng ở `fault=0.2` bị hạ cấp thành `insufficient_evidence` (`needs_investigation`, hoàn `0 BRL`, confidence `0.2`).
  - `L3A_MOCK_025` và `L3A_MOCK_048` (lỗi 503 liên tiếp 3 lần ở `get_order_items`): kết luận sạch ở `fault=0` đều là `late_delivery_logistics` (`action_required`, hoàn phí ship lần lượt `16.13 BRL` và `15.43 BRL`, confidence `0.95`), nhưng ở `fault=0.2` đều rơi về `insufficient_evidence` (`needs_investigation`, hoàn `0 BRL`, confidence `0.2`).

## 2. Naive so với resilient (`day24 simulate`)

```text
scenario           naive   calls | resilient calls retry dedup llm           detail
-----------------------------------------------------------------------------------
happy_path         OK          4 | OK            4     0     0 -             
transient_timeout  CRASH       2 | OK            3     1     0 -             naive: TimeoutError: MCP tool get_payments timed out
server_503_twice   CRASH       1 | OK            4     2     0 -             naive: RuntimeError: MCP tool get_order failed: 503 service unavailable
hung_call          OK          2 | OK            3     1     0 -             
full_outage        CRASH       2 | FALLBACK      4     2     0 -             transient -> insufficient_evidence
not_found          CRASH       1 | FALLBACK      1     0     0 -             not_found -> insufficient_evidence
bad_response       CRASH       2 | FALLBACK      2     0     0 -             invalid_response -> insufficient_evidence
duplicate_calls    OK          5 | OK            2     0     3 -             
llm_primary_down   CRASH       1 | OK            1     0     0 secondary     naive: LLMError: overloaded
llm_bad_json       CRASH       1 | OK            1     0     0 secondary     naive: ValueError: no JSON object in response
llm_all_down       CRASH       1 | FALLBACK      1     0     0 rule_fallback LLM down -> rule
```

Một kịch bản naive crash hoặc gọi trùng, và cơ chế nào trong `resilience.py` sửa nó:
- Kịch bản `server_503_twice`: `naive` gọi thẳng gateway và **CRASH** ngay ở `server_calls=1` với `RuntimeError: 503 service unavailable`. Trong `resilience.py`, `classify()` nhận diện chuỗi `"503"` / `"unavailable"` thuộc `TRANSIENT_MARKERS` → `ErrorKind.TRANSIENT`, sau đó `_call_with_retry()` thực hiện retry với exponential backoff + jitter (`retries=2`, `server_calls=4`), giúp kịch bản hoàn tất `OK`.
- Kịch bản `duplicate_calls`: `naive` thực hiện đủ `server_calls=5` cho 3 lời gọi `get_order` song song + 1 tuần tự + 1 `get_payments`. Trong `resilience.py`, `idempotency_key(case_id, tool, args)` kết hợp cache `_results` và gộp lời gọi đang chạy `_inflight` giúp giảm xuống còn `server_calls=2` (`dedup=3`).

## 3. Phân tích 3 case

### 3.1 Một case `insufficient_evidence`

- **Case:** `L3A_MOCK_007` — Lời khách: *"I paid for order 17730abfa8d9d28e57620c6e99043790 and never heard back. What happened?"*
- **Luồng agent & tool:** `coordinator` giao `order-agent` (`LOOKUP_ORDER`) gọi `get_order(order_id="17730abfa8d9d28e57620c6e99043790")`. Server trả về `data.found = false` kèm cảnh báo `"entity not found in source system"` với `evidence_ref = ev_MOCK__ouNunr8sG9t_ZsBy7kQ4TZ3w3-Dhaxy`.
- **Kết luận & confidence:** Vì `get_order` đã xác nhận đơn hàng không tồn tại trong hệ thống, `order-agent` handoff `ORDER_NOT_FOUND` và hệ thống kết luận `primary_issue = "insufficient_evidence"`, `case_status = "needs_investigation"`, `recommended_refund_brl = 0.0`, `confidence = 0.25`, trích dẫn chính `evidence_ref` trên làm bằng chứng của sự vắng mặt.

### 3.2 Một case có `data_conflicts`

- **Case:** `L3A_MOCK_022` — Lời khách: *"Order e6b23db78d4473c921fb9315e04b5c0f arrived 11 days late. I want compensation."*
- **Luồng agent & tool:**
  - `order-agent` gọi `get_order` (`ev_MOCK_5fayWalGk3Wo0uInVa_NKAPNbV_0eERT`): `order_delivered_customer_date = "2017-05-17 09:30:02"`, `order_estimated_delivery_date = "2017-05-12 00:00:00"`.
  - `shipment-agent` gọi `get_shipment` (`ev_MOCK_-AWgXdPkBlx9c71Q5Zx2YUhcupZ-6WUx`): `delivered_at = "2017-05-18 18:30:02"`, `handed_to_carrier_at = "2017-05-04 11:36:47"`.
  - Phát hiện xung đột trường `delivered_at` giữa `order` và `shipment`, `policy-agent` gọi `get_policy(topic="data_sources")` (`ev_MOCK_pWwyq2pb6TAfJMV_sDT7QIDq7GO6UpmJ`) xác nhận `shipment` là nguồn chuẩn (`POLICY_SHIPMENT_AUTHORITATIVE`), ghi vào `data_conflicts`.
  - `order-agent` gọi `get_order_items` (`ev_MOCK_fDp9bFJIfQvSGBD5I9aLbZOz1pIFqblW`): đơn có 2 item từ 2 seller (`c1d1ebb4745cc43cb6f05e9c8a705c9a` và `cac4c8e7b1ca6252d8f20b2fc1a2e4af`), `shipping_limit_date = "2017-04-26 21:01:54"`, tổng `freight_value = 19.21 + 13.44 = 32.65 BRL`.
  - `policy-agent` gọi `get_policy(topic="late_delivery")` (`ev_MOCK_nKkWeLZu745rXK6h2wjQdBeSYQXZKktY`).
- **Kết luận & confidence:** Vì `handed_to_carrier_at` (`2017-05-04 11:36:47`) trễ hơn `shipping_limit_date` (`2017-04-26 21:01:54`), kết luận `primary_issue = "late_delivery_seller"`, `case_status = "action_required"`, hoàn `32.65 BRL`, `confidence = 0.95`.

### 3.3 Một case bạn làm sai hoặc không chắc

- **Case:** `L3A_MOCK_020` — Lời khách: *"My package for order 556a854645a80f5c86ec936469f6903a came way after the promised date. Not acceptable."*
- **Vấn đề dễ sai:** Nếu so sánh `handed_to_carrier_at` (`2018-04-03 21:32:21`) với `shipping_limit_date` (`2018-04-03 02:47:45`) chỉ theo **ngày lịch** (`2018-04-03 == 2018-04-03`), hệ thống sẽ phân loại nhầm thành `late_delivery_logistics` (giao cho hãng vận chuyển đúng ngày).
- **Cách đã sửa:** Theo đúng quy tắc nghiệp vụ, mốc bàn giao phải so sánh đầy đủ cả **ngày và giờ** qua `_parse_dt()`. Vì `21:32:21 > 02:47:45` cùng ngày, `L3A_MOCK_020` được xác định chính xác là `late_delivery_seller` (`action_required`, hoàn phí ship `13.7 BRL`, `confidence = 0.95`, với 4 `evidence_refs`: `ev_MOCK_fLQw5lK8Se4c0y7PT8vXOrwYURyel-cj`, `ev_MOCK_RujqxTs_ad8t-y8CSPedM5VGcJs2gflH`, `ev_MOCK_nM0UeXct7ixfB5aL8ox6YD8KKUW_m5kv`, `ev_MOCK_s4RZ1wkN4naLGZtgDXU50qbBa8BsMFdP`).

## 4. Giới hạn

Bài là **mô phỏng**. Với mỗi phần, nêu một hệ quả cụ thể cho kết luận của bạn:

| Phần mô phỏng | Hệ quả cho kết luận |
|---|---|
| Dữ liệu theo cấu trúc Olist, có tình huống được tiêm thêm | Các tình huống như `refund_failed`, `duplicate_charge`, hay `data_conflicts` được phân bố đều và sạch hơn thực tế; quy tắc phát hiện không thể trực tiếp suy rộng sang các sàn có schema thanh toán/hoàn tiền phức tạp hơn. |
| Lời khiếu nại sinh từ mẫu câu | Bộ phân loại ý định thuần từ khoá (`_classify_intent`) đạt độ chính xác cao trên mẫu câu tiếng Anh chuẩn, nhưng sẽ giảm độ tin cậy khi gặp tin nhắn tự nhiên đa ngôn ngữ, viết tắt hoặc mơ hồ. |
| Gateway chạy local, lỗi tiêm ngẫu nhiên theo `--fault-rate` | Thí nghiệm chỉ mô phỏng lỗi 503 độc lập theo xác suất cố định trên localhost, chưa phản ánh các sự cố mạng thực tế như lỗi dây chuyền (cascading failure), nghẽn băng thông hay lỗi cấu trúc từ dịch vụ bên thứ ba. |
| Chấm bằng scorer so với đáp án có sẵn | Điểm số đánh giá mức độ khớp với đáp án chuẩn và schema quy ước, chưa đo được trải nghiệm khách hàng thực tế hay chi phí vận hành khi nhân viên CSKH xử lý các case `needs_investigation`. |

## 5. Ghi nhận hỗ trợ

AI đã dùng (công cụ, cho phần nào), tài liệu đã đọc, người đã trao đổi:

- **Công cụ AI đã dùng:** Trợ lý lập trình Antigravity hỗ trợ thiết lập môi trường Windows/Kaggle, rà soát cấu trúc multi-agent trong `src/student_agent/workflow.py`, kiểm tra invariant của `verifier`, và kiểm chứng số liệu báo cáo. Toàn bộ logic trong `workflow.py` đã được đọc hiểu và kiểm tra từng nhánh nghiệp vụ.
- **Tài liệu đã đọc:** `README.md`, `docs/GUIDE.md`, `docs/mock-server.md`, `docs/resilience.md`, `RUBRIC.md`, `RULES.md`, `SUBMISSION.md`, và các schema trong `contracts/schemas/`.
- **Nguồn dữ liệu:** *Brazilian E-Commerce Public Dataset by Olist* (Kaggle, CC BY-NC-SA 4.0) và phần bổ sung của khoá học.

## 6. Bonus (nếu làm)

Không thực hiện phần bài tập nâng cao (bonus) trong lần nộp này.
