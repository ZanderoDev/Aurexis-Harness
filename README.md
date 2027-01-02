# AuraZan Harness

Entry MoonBit untuk Physical-Engineering’s Last Exam. Status pengembangan lokal per 2 Januari 2027 WIB. Source dapat dibangun. Hasil dev resmi, skor, dan kelulusan final belum tersedia.

## Gemini 4 Carbon untuk Stage 1

Manifest memilih `google-cloud/gemini-4-carbon`. Kit memasok nama model, URL proksi dan kredensial saat berjalan. AuraZan menolak ketidakcocokan identitas dengan manifest. Tidak ada pergantian model otomatis.

| Variabel dalam `submission.yaml` | Nilai awal | Pengaruh |
|---|---|---|
| `AURAZAN_EFFORT` | `"adaptive"` | Memilih low, medium atau high per panggilan. Untuk eksperimen gunakan satu level tetap. Nilai lain kembali ke mode adaptif. |
| `AURAZAN_TURNS` | `"220"` | Jumlah percobaan per tugas termasuk retry, maksimum 600. |
| `AURAZAN_OUTPUT_TOKENS` | `"800000"` | Batas kumulatif lokal berdasarkan completion_tokens yang dilaporkan, maksimum 800.000. Tidak mencakup biaya input atau panggilan yang kehilangan laporan usage. |

Anggaran lokal ini merupakan pilihan desain yang perlu diukur. Mode `google-cloud` memakai Chat Completions non-streaming. Mode lokal `openai-compatible` meminta streaming SSE dengan statistik penggunaan. Untuk nama seperti `c/gemini-4-carbon` dan `c/gpt-6.3-astra`, AuraZan mempertahankan ID lengkap dan mengirim `reasoning_effort` sesuai tahap. Mode resmi membatasi keluaran per panggilan pada 32.768 token. Dalam mode streaming batas awalnya 8.192 untuk tahap visual atau split dan 16.384 untuk tahap lain. Setiap retry membagi batas itu menjadi dua hingga 2.048 token. Sisa anggaran keluaran selalu menjadi batas atas. Saat retry visual dalam mode adaptif, effort turun ke medium. Jangan memasukkan kunci atau menimpa variabel `MODEL_*` di manifest. Lihat [alur Carbon dan rancangan eksperimen](AuraZan-Design.md#gemini-4-carbon).

## Jalankan

Gunakan Linux x86-64, bash, curl, tar, coreutils, dan Node 22.23.3 beserta npm. Untuk build resmi, kit menyediakan lingkungan ini. Dari root entry jalankan perintah berikut.

```bash
bash install.sh
PORT=8080 node aurazan.cjs
```

Proses kedua menerima WebSocket v1. Tanpa variabel model dari evaluator, server tidak dapat menyelesaikan pekerjaan model. Build memverifikasi dua SHA-256 SDK MoonBit 1.0.0-rc3+59b6157b9, memakai npm ci dengan lockfile, menjalankan pemeriksaan, uji, dan kompilasi untuk target JS. SDK memakai direktori sementara. Hasil build dan dependensi tetap di direktori entry. Jangan commit node_modules, _build, berkas .env atau aurazan.cjs.

Semua logika keputusan ada di berkas .mbt. Node menjalankan hasil kompilasi. FFI menyediakan primitif WebSocket, HTTP proksi, waktu, digest, kompresi, canvas dan decoding gambar/PDF. Dua peluncur Python di root memenuhi penamaan di halaman Kaggle. Keduanya hanya mengganti proses dengan Node. Manifest tidak memanggil Python. Kode tugas yang diminta pengguna, misalnya sebuah solution.py, dapat tetap ditulis ke kontainer tugas melalui relay.

Untuk pengembangan dengan SDK yang sama di PATH, jalankan `moon check --target js`, `moon test --target js`, dan `moon build --target js --release`. Salin ulang `_build/js/release/build/aurazan.js` ke `aurazan.cjs` setelah build manual. Sertakan `gateway.cjs` di samping `aurazan.cjs` dan jalankan `node --test gateway.test.cjs` untuk menguji parser SSE. Server membaca model_api dalam bentuk satu baris sederhana seperti pada manifest.

## Diagnosis streaming

Periksa log per panggilan. Kolom `http` mencatat status saat header diterima. Nilai 0 berarti klien belum menerima header. Kolom `request_id`, `events`, dan `chars` membantu melacak respons. Jumlah karakter hanya menghitung teks jawaban, tidak menunjukkan jumlah token yang ditagih. Jika ada `failure`, periksa jenis kegagalan, `code` dan status `upstream`. Error di dalam stream dapat terjadi sesudah HTTP 200.

AuraZan tidak menjalankan aksi dari respons yang gagal atau terputus sebelum ada penanda akhir. Jika gateway hanya memberikan `[DONE]` tanpa `finish_reason`, klien hanya meneruskan objek JSON lengkap dengan 1–10 aksi bernama untuk pemeriksaan normal. Statistik penggunaan yang sudah diterima tetap dicatat jika stream gagal.

Setelah empat panggilan gagal berturut-turut, AuraZan berhenti sebelum panggilan kelima. Gangguan gateway sementara, respons terpotong, dan kesalahan format memakai penghitung yang sama. Respons dengan 1–10 aksi bernama yang lolos pemeriksaan format mengatur ulang penghitung. Kesalahan permanen seperti API key tidak valid langsung menghentikan run.

Log `rejected=format code=bare_op consecutive=1/4` berarti model mengirim satu operasi tanpa pembungkus `actions`. Tahap `split` meminta koreksi dengan contoh format. Gambar beserta indeksnya kedaluwarsa setelah respons model, termasuk respons terpotong atau salah format. Model dapat membaca ulang gambar yang diperlukan. Retry akibat gangguan transport mempertahankan lampiran. Jika stream menyertakan pesan lengkap setelah delta, klien memakai pesan lengkap sekali saja dan menolak isi yang bertentangan.

## Uji resmi

Pisahkan dua root Git bersaudara, `ple/` dan `AuraZan-Harness/`. Untuk checkout baru, jalankan dari direktori induk.

```bash
git clone https://github.com/google-research/ple.git ple
git clone https://github.com/ZanderoDev/AuraZan-Harness.git
cd ple
uv run python -m kit models
uv run python -m kit validate ../AuraZan-Harness
```

Untuk membandingkan dengan pemeriksaan di laporan, checkout kit pada `40357c967e22240509792623c54ffd4a61e044d3`. Ulangi dengan kit terbaru sebelum menyerahkan. Siapkan Docker lokal, uv, Harbor, akses baca ke dataset Hugging Face setelah menerima ketentuannya, dan proksi model yang Anda kelola. Simpan MODEL_PROXY_URL, MODEL_PROXY_KEY dan HF_TOKEN di `ple/local.env` di luar entry. Gunakan izin 0600. Jika memakai proksi Vertex AI dari kit, ikuti [panduan penyelenggara](https://github.com/google-research/ple/blob/main/docs/models.md). Panggilan pengembangan dapat berbayar. Jangan memasukkan kunci ke Git, manifest, prompt, atau log. Model yang dipilih harus aktif di proksi. Untuk judge terpisah gunakan JUDGE_BASE_URL bersama JUDGE_API_KEY dan JUDGE_MODEL di luar repo entry.

```bash
uv tool install harbor==0.20.0 --with websockets
uv run python -m kit check ../AuraZan-Harness --env-file local.env --rebuild --cancel-test
uv run python eval/run.py ../AuraZan-Harness --env-file local.env --tasks engineers-estimate-check,lv-cable-sizing --trials 1 --no-export
uv run python eval/run.py ../AuraZan-Harness --env-file local.env --trials 1
uv run python -m kit artifacts ../AuraZan-Harness
uv run python eval/run.py --artifacts ../AuraZan-Harness --env-file local.env
git -C ../AuraZan-Harness add -A
git -C ../AuraZan-Harness diff --cached --stat
```

Tinjau file sebelum commit. Pastikan semua keluaran sah, tidak ada kunci, data sumber yang tidak boleh dibagikan atau perubahan manual hasil ekspor. Jika ada masalah, perbaiki harness dan jalankan ulang tugas. Pertahankan manifest buatan kit. Pemeriksaan pertama dapat berhenti pada tahap artifacts saat belum ada run. Sesudah ekspor dan pemeriksaan, jalankan perintah ini.

```bash
git -C ../AuraZan-Harness commit -m "Record reproducible PLE development run"
uv run python -m kit check ../AuraZan-Harness --env-file local.env --rebuild --cancel-test
uv run python -m kit artifacts ../AuraZan-Harness
git -C ../AuraZan-Harness rev-parse HEAD
```

Cari teks `ready to submit` dan periksa semua peringatan. Kode keluar 0 saja tidak cukup. Pastikan commit yang diserahkan berisi source dan direktori artifacts/ yang sudah diekspor. Jangan mengirim ZIP sebagai pengganti repo GitHub dan Writeup. Lihat [desain, audit, batasan dan rencana evaluasi](AuraZan-Design.md).

## Lisensi

Perangkat lunak AuraZan Harness menggunakan Apache-2.0 dalam LICENSE. Dokumentasi orisinal menggunakan [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Dependensi membawa lisensinya masing-masing. Data kompetisi tunduk pada ketentuan penyelenggara dan tidak disertakan.
