# Architecture Record · Day 24 · Track 3

Tài liệu mô tả kiến trúc hệ thống multi-agent điều tra khiếu nại thương mại điện tử trong `src/student_agent/workflow.py` và hạ tầng `src/student_agent/`.

## 1. System overview

Hệ thống nhận đầu vào từng case từ `inputs/<case_id>.json`, chạy qua CLI `day24 run` để gọi hàm `solve_case(case, gateway, trace)`. Mọi dữ liệu nghiệp vụ đều đi qua `ResilientGateway` tới MCP Evidence Gateway (`day24 mock-server`).

```mermaid
flowchart LR
    IN[/"inputs/*.json"/] --> CLI["day24 run (CLI)"]
    CLI --> COORD["coordinator (solve_case)"]
    COORD -- "task_assigned" --> SPEC["Specialists: order / payment / shipment / refund / policy"]
    SPEC -- "gateway.call()" --> RG["ResilientGateway (idempotency, retry, timeout)"]
    RG -- "MCP HTTP + Bearer key" --> MCP["MCP Evidence Gateway (9 tools)"]
    SPEC -- "handoff + evidence_ref" --> VER["verifier (_verify_output)"]
    VER --> OUT[/"outputs/*.json + traces/trace.jsonl + results/runs.csv"/]
    OUT --> PKG["day24 package → submission/submission.zip"]
```

## 2. Agent ownership

Mỗi agent chỉ được gọi các tool thuộc miền của mình (nguyên tắc least-privilege); `coordinator` và `verifier` không gọi MCP tool nào.

| Actor | Input | Trách nhiệm | Tool MCP được phép | Output / Handoff |
| --- | --- | --- | --- | --- |
| `coordinator` | `case` (`case_id`, `referenced_order_ids`, `customer_message`) | Đọc lời khiếu nại, phân loại ý định (`delivery` / `payment` / `general`), điều phối specialist theo trạng thái đơn, tổng hợp bản nháp output | Không gọi tool | `task_assigned` tới specialist; gửi bản nháp cho `verifier` |
| `order-agent` | `case_id`, `order_id` | Kiểm tra sự tồn tại và trạng thái đơn hàng (`canceled`, `unavailable`, `delivered`); lấy danh sách item, giá, phí ship, `seller_id`, `shipping_limit_date` | `get_order`, `get_order_items` | `ORDER_FOUND` / `ORDER_NOT_FOUND`, `ITEMS_LOADED` / `NO_ITEMS` |
| `payment-agent` | `case_id`, `order_id` | Lấy danh sách thanh toán, lọc `status="captured"`, tính tổng đã thu, phát hiện `duplicate_charge` (cùng `authorization_id` và số tiền) hoặc `payment_mismatch` | `get_payments` | `PAYMENTS_LOADED` |
| `shipment-agent` | `case_id`, `order_id` | Lấy thông tin vận chuyển (`handed_to_carrier_at`, `delivered_at`, `estimated_delivery_date`, `carrier_id`), phát hiện trễ giao và xung đột ngày giao với `order` | `get_shipment` | `SHIPMENT_LOADED` / `SHIPMENT_NOT_FOUND` |
| `refund-agent` | `case_id`, `order_id` | Kiểm tra yêu cầu hoàn tiền hiện có (`pending` trong SLA hay `failed`) cho đơn đã huỷ | `get_refunds` | `REFUNDS_FOUND` / `NO_REFUNDS` |
| `policy-agent` | `case_id`, `topic` | Truy vấn luật nghiệp vụ (`refund`, `refund_sla`, `late_delivery`, `payments`, `data_sources`) để áp dụng tiền hoàn, bên chịu trách nhiệm và nguồn tin cậy | `get_policy` | `policy_decided` (`APPLY_<TOPIC>_POLICY`) + `POLICY_<TOPIC>_READY` |
| `verifier` | Bản nháp output + `consumed_refs` | Kiểm tra 7 invariant về evidence, schema logic, tổng tiền hoàn, trách nhiệm và confidence; hạ cấp nếu không đạt | Không gọi tool | `verification_completed` (`PASS` / `PASS_INSUFFICIENT_EVIDENCE` / `DOWNGRADED_INVARIANT_FAILED`) |

## 3. Giao tiếp giữa các agent

- **Message envelope & correlation:** `coordinator` điều phối các specialist qua các hàm bất đồng bộ có chữ ký chuẩn `(cid, ..., gateway, tracer)` gắn chặt với `case_id` hiện tại. Mọi sự kiện giao tiếp được ghi qua `_TraceHelper` với `case_id` nhất quán.
- **Điều kiện handoff & tránh vòng lặp:** Luồng thực thi là DAG có hướng (acyclic): `order-agent` chạy trước; nếu `found=false` thì dừng nhánh điều tra và chuyển thẳng sang kết luận `insufficient_evidence`. Nếu đơn tồn tại, `coordinator` rẽ nhánh duy nhất theo `order_status` (`canceled` → `refund-agent` → `payment-agent`/`policy-agent`; `unavailable` → `order-agent` items + `payment-agent` + `policy-agent`; `delivered` → `shipment-agent` hoặc `payment-agent` theo intent). Không có vòng lặp gọi lại giữa các specialist.
- **Timeout & observability:** Mỗi lời gọi MCP qua `ResilientGateway` chịu giới hạn `call_timeout=60.0s`. Trace chỉ ghi sự kiện và `decision_code` quan sát được (`task_assigned`, `tool_result_consumed`, `handoff`, `policy_decided`, `verification_completed`), tuyệt đối không ghi prompt, chain-of-thought hay dữ liệu cá nhân.

## 4. Evidence lifecycle

1. **Validate response:** Mọi response từ MCP server đều được `mcp_gateway.py` kiểm tra theo schema `day24-mcp-evidence-v1` (có `evidence_ref`, `result_hash`, `domain`, `data`).
2. **Ghi nhận & liên kết:** Ngay khi specialist nhận được evidence, `_TraceHelper.consumed()` lưu `evidence_ref` vào tập `consumed_refs` của case hiện tại và emit sự kiện `tool_result_consumed` với `actor`, `tool_name` và `evidence_refs`.
3. **Trích dẫn có chọn lọc:** Chỉ những `evidence_ref` thực sự tham gia vào suy luận của case mới được đưa vào `output["evidence_refs"]`. Trường hợp `data.found=false` (ví dụ đơn không tồn tại) vẫn trả về `evidence_ref` hợp lệ và được trích dẫn làm bằng chứng cho `insufficient_evidence`.
4. **Cô lập theo case:** `idempotency_key(case_id, tool, args)` băm kèm `case_id`, và `CLI` gọi `gateway.forget_case(case_id)` sau mỗi case để không bao giờ tái sử dụng evidence giữa các case.

## 5. Failure policy

| Failure | Retry? | Fallback | Trace event/code |
| --- | --- | --- | --- |
| MCP timeout / 5xx / 429 (ví dụ `503 service unavailable, try again`) | Có: tối đa 3 lần (`max_attempts=3`), exponential backoff (`base_delay=0.5s`, `max_delay=8.0s`) + jitter `0.25`, `call_timeout=60s` (`resilience.py`) | Hết lần retry thì raise `GatewayError(transient)`, CLI ghi `insufficient_evidence` / `needs_investigation`, confidence `0.2`, hoàn `0 BRL` (`fallback.py`) | `verification_completed`, `FALLBACK_TOOL_TRANSIENT` |
| Not found (HTTP 404 hoặc `NOT_FOUND_MARKERS`) | Không: cache âm theo idempotency key (`PERMANENT_KINDS`) | `try_call` để agent tự hạ cấp kết luận, hoặc CLI fallback; riêng `data.found=false` từ MCP là evidence hợp lệ | `FALLBACK_TOOL_NOT_FOUND` (nếu lỗi) hoặc `ORDER_NOT_FOUND` (nếu `found=false`) |
| Response sai evidence contract | Không | Fallback `insufficient_evidence`, không dùng dữ liệu hỏng | `verification_completed`, `FALLBACK_TOOL_INVALID_RESPONSE` |
| LLM lỗi / timeout / JSON hỏng | Failover qua provider kế tiếp, circuit breaker (`llm_gateway.py`) | Rule fallback bắt buộc (`_classify_intent` thuần luật trong `workflow.py`) | Không trace prompt; chỉ dùng rule fallback |
| Source conflict (`order.delivered_at` != `shipment.delivered_at`) | Không | Gọi `get_policy(topic="data_sources")`, chọn nguồn `shipment` làm nguồn chuẩn cho `delivered_at` và ghi nhận vào `data_conflicts` | `policy_decided` (`APPLY_DATA_SOURCES_POLICY`), `resolution_code: POLICY_SHIPMENT_AUTHORITATIVE` |
| Invalid specialist result / Verifier phát hiện vi phạm invariant | Không | `_verify_output()` hạ cấp bản nháp về `insufficient_evidence` / `needs_investigation`, confidence `0.2`, hoàn `0 BRL`, giữ lại các `consumed_refs` hợp lệ | `verification_completed`, `DOWNGRADED_INVARIANT_FAILED` |

## 6. Verification invariants

Trước khi finalize, `_verify_output()` kiểm tra 7 bất biến xác định (deterministic invariants):
1. **Evidence ownership & non-empty:** `output["evidence_refs"]` không rỗng và mọi `ref` đều nằm trong `tracer.consumed_refs` của chính case đó.
2. **Confidence bounds:** `0.0 <= confidence <= 1.0`.
3. **Money totals:** Mọi `refund_lines[].amount_brl >= 0` và tổng `refund_lines` làm tròn 2 chữ số thập phân bằng `recommended_refund_brl`.
4. **No-action consistency:** Khi `case_status == "no_action"`, `recommended_refund_brl == 0.0`, `refund_lines == []` và không có `resolution_actions` nào bắt đầu bằng `REFUND_`, `ISSUE_`, `REISSUE_`.
5. **Action-required consistency:** Khi `case_status == "action_required"`, `resolution_actions` phải có ít nhất 1 hành động duy nhất.
6. **Insufficient-evidence consistency:** Khi `primary_issue == "insufficient_evidence"`, bắt buộc `case_status == "needs_investigation"`, `recommended_refund_brl == 0.0`, `refund_lines == []` và `confidence <= 0.35`.
7. **Entity & responsibility consistency:** Mọi `responsible_parties` có `party_type == "seller"` phải có `party_id` nằm trong `affected_entities.seller_ids`. Ngoài ra, CLI kiểm tra thêm toàn bộ output và trace theo JSON Schema (`l3a-output-v2`, `trace-event-v1`).

## 7. Reproducibility

- **Môi trường & cấu hình:** Python `3.12.10` (CPU-only, không dùng GPU), cài đặt từ `pyproject.toml` (`httpx2`, `jsonschema[format]`, `mcp`, `python-dotenv`, `pytest`, `ruff`). Chế độ phân loại thuần luật (`LLM_PROVIDER=` để trống trong `.env`), không có yếu tố ngẫu nhiên trong `solve_case()`.
- **Chính sách retry & concurrency:** Thực thi tuần tự từng case (`concurrency=1`), `RetryPolicy(max_attempts=3, base_delay=0.5, max_delay=8.0, jitter=0.25, call_timeout=60.0)`.
- **Lệnh chạy lại toàn bộ:**
  - Terminal 1: `day24 mock-server`
  - Terminal 2: `day24 run --note "final"`, `day24 validate`, `day24 package`, `day24 verify --mssv 2A202603947`, `ruff check .`, `pytest -q`.
