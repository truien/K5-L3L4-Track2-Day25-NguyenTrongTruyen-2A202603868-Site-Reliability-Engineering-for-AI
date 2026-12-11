# Báo cáo Day 25 — SRE cho dịch vụ LLM

**Họ tên** Nguyen Trong Truyen · **MSSV** 2A202603868

**Máy đo** AMD Ryzen 7 H 260, 8 lõi vật lý, 16 luồng, Ubuntu 26.04.1 LTS, Python 3.13.18

## Phần A — SLI, SLO và baseline

**A1.** SLI latency là tỷ lệ request thành công nhận token đầu tiên trong 800 ms, tương ứng với mục tiêu TTFT p95 ≤ 800 ms. TTFT đo thời gian người dùng phải chờ trước khi thấy phản hồi. TPOT đo thời gian trung bình giữa các token sau đó, phản ánh tốc độ phản hồi tiếp tục xuất hiện. SLI khả dụng là số request HTTP 200 chia cho tổng số request trong cửa sổ 30 ngày. Harness còn báo `good_rate`, với mẫu số là toàn bộ request và tử số là số request vừa trả 200 vừa đạt ngưỡng TTFT.

**A2.** Mình lọc dòng có `status == 200` và `ttft_ms` khác null trong `baseline.requests.jsonl`, sắp xếp TTFT tăng dần và lấy chỉ số từ 0 là `min(n - 1, int(0.95 * n))`. Starter có 137 mẫu, chỉ số 130 cho 165.7 ms, khớp `results/before/baseline.json`. Policy cuối có 137 mẫu, chỉ số 130 cho 166.5 ms, khớp `results/baseline.json`. Tỷ lệ thành công của lượt cuối là 100.00%. Biểu diễn percentile theo chỉ số của harness giúp tái lập kết quả mà không cần nội suy. Log và span có thể đối chiếu qua `correlation_id` và `trace_id` trong hai tệp JSONL cùng lượt chạy.

**A3.** Với SLO 99%, ngân sách lỗi là 1% lượng request trong 30 ngày. Cửa sổ có 43.200 phút, tương đương 432 phút gián đoạn toàn phần khi tải đều. Tại 300 request/phút, ngân sách là 129.600 request lỗi.

## Phần B — Resilience dưới chaos

**B1.** Mỗi ô lần lượt ghi tỷ lệ thành công, p95 TTFT (ms) và số lượt gọi provider trên mỗi request. Dấu — biểu thị lượt chạy không có request thành công để tính p95.

| Thay đổi và bằng chứng | `errors` | `outage` | `ratelimit` |
|---|---:|---:|---:|
| Starter · `results/before/chaos.json` | 76.81% / 152.3 / 1.000 | 0.00% / — / 1.000 | 85.19% / 167.8 / 1.000 |
| Retry và backoff, 2 lần gọi tối đa · `results/experiments/retry/chaos.json` | 94.20% / 190.5 / 1.232 | 0.00% / — / 2.000 | 85.19% / 167.9 / 1.000 |
| Thêm breaker · `results/experiments/breaker/chaos.json` | 94.20% / 190.5 / 1.232 | 0.00% / — / 0.203 | 85.19% / 168.0 / 1.000 |
| Bật fallback · `results/experiments/fallback/chaos.json` | 100.00% / 155.7 / 1.290 | 100.00% / 89.5 / 1.203 | 85.19% / 167.7 / 1.074 |
| Policy cuối có bucket và shedding · `results/chaos.json` | 100.00% / 155.7 / 1.290 | 100.00% / 89.9 / 1.203 | 85.19% / 168.1 / 1.074 |

**B2.** Policy cho retry 500, 502, 503 và 504 vì chúng có thể là lỗi tạm thời của upstream. Mỗi model có tối đa hai lần gọi và có thể chuyển sang `fallback-small`. Full jitter lấy mẫu đều từ 0 đến trần backoff, bắt đầu ở 50 ms và tăng theo cấp số nhân đến 200 ms. Một lần retry trên mỗi model có trần jitter 50 ms. Retry 400 lặp lại request sai và retry 401 lặp lại thông tin xác thực sai, đều tiêu thêm lượt gọi. Timeout mỗi lượt gọi giữ ở 10 giây theo starter. Đây là timeout I/O, nên một lần gọi chờ timeout vẫn có thể vượt mục tiêu TTFT.

Breaker mở sau 5 lỗi liên tiếp và dành 2 giây cooldown trước khi cho một request thăm dò. Ngưỡng 5 giúp một vài lỗi rời rạc ít làm chuyển model, còn sự cố liên tục mở breaker nhanh. Hook `allow()` chạy một lần cho mỗi model, nên gateway vẫn có thể thực hiện retry đã được phép dù breaker vừa mở. Breaker dùng khóa và bỏ qua kết quả cũ từ các request đã được cấp quyền trước lần mở gần nhất. Với outage, fallback xử lý 100% request thành công trong lượt cuối (`results/chaos.json`).

**B3.** Giá trị `retry-after` mà provider mô phỏng gửi là ít nhất 1 giây. Với TTFT 800 ms, chờ đủ header đã vượt mục tiêu trước khi model trả token đầu. Khi có retry dùng header, `backoff_delay` coi header là ngưỡng chờ tối thiểu. Policy cuối dừng retry cùng model với HTTP 429. Fallback vẫn có thể bị 429 vì hai model chia quota input token theo API key. Breaker nhận kết quả thành công hoặc thất bại từ gateway, nên các 429 liên tiếp cũng có thể làm mở breaker.

Trong phép thử bật retry 429 và giữ các tham số khác của policy cuối, `results/experiments/retry429/chaos.json` ghi success **90.12%**, good rate **81.48%**, p95 **1116.4 ms** và amplification **1.333**. Lượt cuối `results/chaos.json` ghi success **85.19%**, good rate **85.19%**, p95 **168.1 ms** và amplification **1.074**. Mình ưu tiên tỷ lệ phản hồi trong ngưỡng TTFT và giảm lượt gọi khi key đang thiếu quota. p95 trong bảng chỉ tính trên các request thành công. Vì vậy mình dùng thêm `good_rate` để đo tỷ lệ người dùng thực sự nhận phản hồi đúng hạn.

## Phần C — Công bằng giữa tenant và load shedding

**C1.** Với 6 slot và thời gian giữ slot xấp xỉ 0,38 giây, công suất bão hòa của model chính khoảng 16 request/s. Chọn 9,5 request/s mỗi tenant để một tenant chạy đều còn chừa khoảng 6,5 request/s cho tenant khác. Burst 12 cho phép một đợt đến dồn ngắn như ở baseline. Khi nhiều tenant dồn tải đồng thời, ngưỡng 12 in-flight giới hạn lượng công việc trong gateway. Với 6 slot và tải đồng nhất, ngưỡng này tương đương khoảng một nhóm 6 request đang chạy và một nhóm 6 request có thể chờ. Token bucket dùng đồng hồ monotonic, nạp theo thời gian trôi qua và trừ token dưới cùng một khóa.

**C2.** `shop` có good rate từ **11.11% lên 97.22%** và TTFT p95 từ 9382.3 xuống 402.1 ms. Tenant `noisy` có good rate từ **6.56% lên 33.11%** và TTFT p95 từ 9344.5 xuống 445.2 ms. Log lượt cuối ghi 199 request của `noisy` bị chặn theo bucket, 5 request của `noisy` và 1 request của `shop` bị shed. Các request bị từ chối theo bucket có 429 và `reason=tenant_rate_limit`. Gateway trả 503 với `reason=shed` khi tín hiệu in-flight chạm ngưỡng, giúp hạn chế việc nhận thêm request vào hàng đợi dài. Nguồn số đo là `results/before/fairness.json`, `results/fairness.json` và log `results/fairness.requests.jsonl`.

**C3.** Ba replica có ba bucket riêng thì một tenant phân tải đều có thể dùng gần gấp ba tốc độ và burst. Bản production cần bucket theo tenant dùng chung, chẳng hạn lưu token và thời điểm nạp ở Redis, dùng Lua để nạp, kiểm tra và trừ trong một thao tác nguyên tử. Với LLM, cần trừ theo input token và dự trữ quota đầu ra dựa trên giới hạn sinh, rồi đối soát theo token đầu ra thực tế.

## Phần D — Capacity, đầu gối và Little's law

**D1.** Goodput là số request thành công trong ngưỡng TTFT chia cho 6 giây phát tải của mỗi bậc.

| Offered (request/s) | Goodput starter (request/s) | Goodput policy (request/s) | p95 TTFT policy (ms) |
|---|---:|---:|---:|
| 4 | 3.5 | 3.5 | 151.6 |
| 8 | 6.33 | 6.33 | 176.6 |
| 12 | 11.83 | 11.83 | 368.6 |
| 16 | 17.5 | 17.0 | 427.7 |
| 20 | 10.17 | 16.83 | 492.4 |
| 24 | 10.5 | 17.0 | 486.1 |
| 28 | 3.33 | 17.5 | 486.9 |

Starter bắt đầu xuống dưới mốc 99% good rate ở **20 request/s**. Policy cuối xuống dưới mốc này ở **16 request/s** do chủ động từ chối khi bắt đầu có áp lực tải. Ở 28 request/s, goodput giữ **17.5 / 17.5 = 100.00%** so với đỉnh của chính policy. Nguồn là `results/before/ramp.csv`, `results/ramp.csv` và hai tệp `ramp_meta.json` tương ứng. Mốc `first_step_below_slo_rps` dùng good rate, nên việc từ chối sớm vẫn có thể làm bậc đó trượt mốc dù p95 của request thành công thấp.

**D2.** Trung bình `total_ms` của 137 request thành công ở baseline starter là 377.8 ms (`results/before/baseline.requests.jsonl`). Lấy `W ≈ 0.3778` giây và `L = 6`, Little cho `λ ≈ 15.88` request/s. So với goodput cực đại 17.5 của starter và 17.5 của policy cuối trong hai tệp `ramp_meta.json`, các kết quả cùng cỡ với công suất ước lượng. Phép ước lượng dùng thời gian đầu cuối ở tải nhẹ làm xấp xỉ thời gian giữ slot, nên bao gồm một phần overhead và chờ ngắn. Harness chia số request tốt cho 6 giây phát tải và vẫn đợi các request cuối hoàn thành. Một bậc ngắn vì thế có thể báo goodput cao hơn công suất bão hòa dài hạn.

**D3.** Bậc cao nhất của policy cuối còn đạt 99% good rate trong phép đo là 12 request/s, với goodput 11.83 request/s (`results/ramp.csv`). Lấy 11.83 request/s mỗi cặp làm mốc quan sát, chừa 20% headroom cho tải dồn thì công suất kế hoạch là 9.46 request/s mỗi cặp. Cần **7 cặp** cho 60 request/s theo phép tính `ceil(60 / 9.464)`. Giả định các cặp gateway/provider chia tải đều, mỗi provider có đủ 6 slot, workload vẫn sinh 32 token/request và quota upstream tăng theo số replica. Harness đo cặp gateway/provider cùng nhau, vì vậy bố trí một replica gateway cho mỗi provider trong ước lượng này. Để định cỡ riêng gateway, cần đo gateway với upstream đủ dư và đo lại good rate ở tải mục tiêu.

## Phần E — Cảnh báo, runbook và postmortem

**E1.** Burn rate là tỷ lệ lỗi trong cửa sổ chia cho ngân sách lỗi 1%. Rule kích hoạt khi cả hai cửa sổ vượt ngưỡng. Cửa sổ dài tích lũy bằng chứng và cửa sổ ngắn kiểm tra sự cố vẫn tiếp diễn. Với lượng request đều, tỷ lệ ngân sách tiêu ở ngưỡng được tính bằng `burn_rate × cửa_sổ_dài / 43.200`.

| Rule | Cửa sổ dài / ngắn | Burn rate | Ngân sách ở ngưỡng |
|---|---:|---:|---:|
| `page-fast` | 60 phút / 5 phút | 14,4× | 2% |
| `page-slow` | 360 phút / 30 phút | 6× | 5% |
| `ticket-sustained` | 4.320 phút / 360 phút | 1× | 10% |

Replay page `fast_burn` sau 34 phút và `slow_burn` sau 273 phút, mở ticket cho `chronic` sau 2200 phút và không page sự cố này. `blip` cũng không bị page và `noise_pages` bằng 0. Nguồn là `results/alerts.json`. Budget đo được trong phát lại thay đổi theo số request ở từng phút.

**E2. Runbook cho `page-fast`.**

1. Nhận page và xác định thời điểm bắt đầu, lưu lượng, tỷ lệ lỗi và burn rate 5 phút/60 phút. Xem TTFT p95, TPOT, good rate và độ sâu hàng đợi hoặc in-flight nếu dashboard có số liệu.
2. Phân nhóm log theo `tenant`, `status`, `reason` và `model`. Dùng `fallback`, `attempts` và `correlation_id` để đối chiếu lượt thử với trace. Nếu 503 hoặc 504 từ upstream tăng, kiểm tra sức khỏe model chính, trạng thái breaker và khả năng của fallback. Nếu 429 tăng, phân biệt `tenant_rate_limit` với `provider_429` và kiểm quota theo key.
3. Nếu model chính lỗi và fallback còn capacity, ưu tiên chuyển lưu lượng sang fallback rồi theo dõi TTFT, success rate và tỷ lệ fallback. Nếu một tenant lấn tải, giảm tốc độ của tenant đó ở lớp admission. Nếu lỗi do quota upstream, giảm tải vào hoặc yêu cầu tăng quota. Nếu attempts tăng nhanh, giảm retry trong lúc khôi phục.
4. Chuyển cấp cho chủ sở hữu upstream nếu lỗi tiếp tục sau 10 phút giảm thiểu, fallback không đủ tải, hoặc burn ngắn vẫn vượt ngưỡng và tăng. Đóng incident khi burn ngắn dưới ngưỡng trong hai cửa sổ 5 phút liên tiếp, availability và TTFT phục hồi trong cửa sổ kiểm tra, rồi xác nhận primary có thể nhận tải trở lại theo từng bước.

**E3. Postmortem `fast_burn`.**

- **Tác động** Sự cố kéo dài 60 phút với tỷ lệ lỗi mục tiêu của mô phỏng 25%, tiêu 4.66% ngân sách lỗi 30 ngày sau khi trừ mức lỗi nền (`results/alerts.json`, trường `incidents.fast_burn`).
- **Timeline** Sự cố bắt đầu ở phút 7800. Page đầu tiên đến ở phút 7834, tức sau 34 phút. Mô phỏng ngừng bơm lỗi ở phút 7860.
- **Nguyên nhân mô phỏng** Timeline bơm lỗi trực tiếp. Giả thuyết vận hành là số lỗi 503 của model chính tăng trong giờ cao điểm trong lúc khả năng chuyển sang fallback chưa đủ. Cần log `status` theo model, biểu đồ in-flight và mức quota tại thời điểm đó để kiểm chứng.
- **Điều làm tốt** Cảnh báo phát page trong thời gian sự cố và không page vì `blip` trong lần phát lại.
- **Điều cần cải thiện** Cửa sổ dài khiến page đến sau khi sự cố đã kéo dài đáng kể. Cần theo dõi thêm 503 theo model và tỷ lệ fallback để người trực xác định giảm thiểu sớm.
- **Hành động** Chủ sở hữu gateway diễn tập chuyển fallback khi model chính lỗi 503 và ghi success rate, TTFT p95, amplification. Chủ sở hữu quan sát vận hành bổ sung biểu đồ lỗi, quota và fallback theo model trước buổi diễn tập tiếp theo. SRE trực cập nhật runbook và xác nhận các bước bằng một lượt replay.

## Ghi chú dùng AI

OpenAI Codex triển khai hướng dẫn làm bài và hỗ trợ sửa code