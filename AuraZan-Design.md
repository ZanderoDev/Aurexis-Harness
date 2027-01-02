# AuraZan Harness • desain dan audit PLE

**Status 2 Januari 2027 WIB** — Build bersih lokal dan uji sintetis lulus. Belum ada skor dev, validasi Docker, verifikasi reproduksibilitas, atau bukti peningkatan di PLE. Dokumen ini adalah catatan desain. Writeup Kaggle memerlukan data eksperimen nyata.

## Alasan rancangan

Risiko terbesar yang bisa dicegah oleh perangkat lunak adalah menyerahkan berkas yang salah, atau menyerahkan beberapa versi perhitungan yang saling bertentangan. Pilihan yang murah juga bisa merusak skor jika satu beban puncak melanggar batas kelayakan. Karena itu AuraZan memisahkan tiga pertanyaan.

1. Dari dokumen mana batas dan skenario berasal?
2. Pilihan mana yang memenuhi semua pemeriksaan keras yang berhasil dirumuskan untuk semua skenario?
3. Apakah angka yang sama benar-benar tersimpan pada lokasi yang akan dibaca penilai?

Model memilih sumber dan mendefinisikan perhitungan. MoonBit menghitung setiap kombinasi kandidat dan kasus, menyimpan kasus terburuk setiap syarat, serta mengikat hasil ke beberapa format. Kelayakan internal hanya berlaku untuk rumus dan kasus yang dimasukkan. Tidak ada akses ke nilai G penyelenggara saat runtime.

```mermaid
flowchart TD
  T["Instruksi dan batas waktu"] --> P["Daftar jalur keluaran"]
  T --> E["Dokumen, piksel dan MCP"]
  E --> S["Syarat, satuan dan skenario"]
  S --> C["Bandingkan kandidat per item"]
  C -->|Gagal| W["Kasus terburuk dan selisih"]
  W --> S
  C -->|Layak secara lokal| R["Angka terpilih dan versi"]
  E -->|Tugas naratif| F["Templat berkas"]
  R --> F
  P --> F
  F --> A["Tulis dan baca ulang"]
  A -->|Tidak cocok| F
  A -->|Sesuai| D["Audit akhir dan done"]
  T -->|Pembatalan| X["done dengan status parsial"]
```

## Gemini 4 Carbon

[Google DeepMind](https://deepmind.google/models/model-cards/gemini-4-carbon/) menyoroti penalaran teknik bertahap sekaligus risiko halusinasi, latensi dan penggunaan token tinggi. [Panduan Google Cloud](https://docs.cloud.google.com/gemini/platform/models/guides/gemini-4-carbon) menetapkan default medium. [Proksi PLE](https://github.com/google-research/ple/blob/40357c967e22240509792623c54ffd4a61e044d3/docs/models.md) memilih high jika level dihilangkan. Karena itu setiap permintaan Carbon mengirim `reasoning_effort` secara eksplisit.

Jendela 1.048.576 token dibagi antara masukan dan keluaran, termasuk penalaran. PLE membatasi segmen Carbon non-streaming pada 32.768 token. AuraZan memecah pekerjaan antarrespons dan membuang aksi dari respons terpotong. Tidak ada `thinkingBudget`, parameter sampling, alat hosted, cache eksplisit Carbon, API Interactions atau pemanggilan lanjutan di luar gateway. Fitur masukan Office asli pada API Google tidak diasumsikan tersedia lewat Chat Completions. Gunakan pratinjau XML, alat tugas dan pembacaan kembali.

### Alokasi penalaran

Aturan dievaluasi dari atas ke bawah di `carbon.mbt`. Ini hipotesis efisiensi untuk diuji dengan skor dan biaya nyata.

| Kondisi pertama yang terpenuhi | Level adaptif | Tujuan |
|---|---|---|
| Satu panggilan tersisa, ≤4.096 token keluaran tersisa atau waktu ≤2 kali cadangan | low | Menuntaskan berkas atau menyatakan bagian yang belum selesai |
| Respons terpotong atau JSON salah | medium | Menghasilkan satu aksi yang lebih kecil |
| Kesalahan, pengulangan, kemajuan terhenti atau studi tertahan | high | Memperbaiki sumber masalah tanpa melemahkan syarat |
| Gambar tersedia | high | Mencocokkan detail dengan halaman, satuan dan revisi |
| Semua target terdeklarasi terverifikasi | high | Menemukan keluaran terlewat dan menilai isi berkas |
| Seusai read, calc, study, inspect atau selama ada studi aktif | high | Memeriksa kasus pembatas dan nilai lintas berkas |
| Seusai inventory atau search | low | Memilih sumber yang akan dibaca |
| Kondisi lain termasuk pembukaan biasa | medium | Menjalankan pekerjaan umum |

### Konteks yang bisa diperiksa

Instruksi sistem dan katalog operasi tetap sama. Bagian pengguna diawali tugas, direktori kerja, batas relay dan daftar alat. Prefiks stabil memberi kesempatan pada cache implisit Google mulai 4.096 token bersama. Tidak ada pengisian token buatan atau jaminan cache hit. Gambar dan status terkini menyusul. `image_index` mencatat urutan lampiran dan sidik sumber. PDF mencantumkan halaman, zoom serta crop. Maksimum tiga gambar dikirim per keputusan. Gambar berlebih ditandai dan dapat diminta ulang. Gambar dipertahankan saat jawaban terpotong atau gagal membentuk daftar aksi.

Riwayat menyimpan 32 hasil terakhir. Model dapat mengirim `"pin":["0123456789ab"]` memakai ID aktual yang terlihat untuk menyimpan sampai enam cuplikan, masing-masing hingga sekitar 8.000 karakter. Daftar baru menggantikan seluruh pilihan. ID asing membatalkan perubahan. `"pin":[]` menghapus pilihan. Penyematan mempertahankan hasil tekstual, termasuk metadata gambar, tanpa menyimpan piksel dalam konteks berikutnya. Bukti yang disematkan tetap perlu diperiksa saat revisi berubah. Catatan model, checkpoint, status studi dan daftar jalur yang hilang dipisahkan. Keberadaan hash hanya menunjukkan berkas pernah lolos pemeriksaan struktur dan byte.

### Pengukuran

Bandingkan Carbon adaptif dengan Carbon medium tetap dan high tetap pada salinan terpisah. Pertahankan data, batas panggilan, judge dan batas keluaran yang sama. Pasangkan setiap tugas menurut ID. Uji pengaruh pin dengan menghilangkan instruksi dan penyimpanan pin dalam varian terpisah. Catat fase, level, durasi HTTP dan status dari frame log, lalu cocokkan dengan usage per panggilan. Ukur hit cache dari token yang dilaporkan. Gunakan biaya evaluator untuk grafik. Laporkan kasus tanpa usage dan timeout terpisah. Pengujian lokal memakai jawaban sintetis dan tidak membuktikan peningkatan skor atau penurunan biaya.

## Contoh yang benar-benar diuji

Dalam kasus sintetis, katalog memuat kapasitas 12, 18, dan 25 kN dengan biaya meningkat. Skenario pertama memerlukan 16 kN. Sistem memilih B, yaitu 18 kN. Percobaan 50 kN gagal. Berkas terbitan sebelumnya bertahan, tetapi penyelesaian penuh diblokir. Ketika masukan yang benar menunjukkan kebutuhan 21 kN, kandidat C terpilih. Templat `{{s:choice}}` dan `{{s:peak:cap}}` memicu penerbitan ulang tujuh berkas terkait. Model IFC yang tidak bergantung pada kapasitas tidak ditulis ulang.

Pembaca independen memeriksa angka 25 di XLSX, hasil rumus 50, kesamaan teks di MD, PDF, DOCX dan anggota ZIP, dimensi PNG, jumlah entitas DXF serta geometri IFC. Pengujian tidak menilai interpretasi gambar oleh model atau kebenaran teknik bangunan. Stub memberi respons yang telah ditentukan. Skenario tidak berasal dari data PLE.

## Hubungan dengan penilaian

Untuk bagian tugas yang memakai skor berbasis kendala dan sasaran, skor per item adalah `s = 0.4 p + 0.6 G O′`. Nilai p adalah proporsi seluruh syarat yang lolos. G menjadi 0 jika ada satu saja syarat keras yang gagal. Batas atas kontribusi item itu lalu 0,4. Untuk minimisasi biaya, O memakai rasio batas bawah tersertifikasi terhadap biaya desain. Normalisasi `O′ = clip((O − O_naive)/(1 − O_naive), 0, 1)`, dengan O_naive nol bila tidak ada baseline. Ambil rata-rata per item, lalu rata-rata skor tugas yang dinormalisasi. Hasil yang hilang bernilai nol. Beberapa tugas mempunyai penilaian khusus, termasuk rute MEP dan desain tapak dalam paper. Jangan menerapkan rumus ini ke semua tugas.

AuraZan memprioritaskan jumlah pelanggaran keras, jumlah syarat lolos, sasaran terburuk lintas skenario, lalu margin relatif terburuk. Ini heuristik konservatif. Tanpa batas bersertifikat, ia tidak menghitung O′ fiktif. Kandidat mahal dengan satu syarat lunak lebih baik bisa terpilih walau skor resmi lebih rendah. Uji urutan prioritas ini melalui ablasi.

Berdasarkan pembacaan eval/dev_set.yaml pada commit di bawah, ada 12 checks, 3 checks-judge dan 14 rubric. Sebanyak 15 tugas hanya membaca keluaran, sedangkan 14 juga membaca pesan akhir. Tugas rubric mengandalkan penilaian berbobot atas bukti yang tampak dalam file. Pada checks-judge, pemeriksaan programatik dilengkapi keputusan judge untuk bagian tertentu. Sertakan satuan, sumber, keputusan, batasan dan lokasi bukti di dalam hasil yang diminta. Gunakan ringkasan final yang tepat. Untuk binary yang tidak diekstrak langsung, hormati format yang diminta dan beri penjelasan pendamping hanya jika diizinkan.

## Implementasi

| Modul | Tanggung jawab | Batas |
|---|---|---|
| main.mbt, mcp.mbt | WebSocket v1 per koneksi, korelasi id, cancel, HTTP MCP JSON/SSE, sesi, versi, pagination, pencarian schema | Satu permintaan relay aktif, di bawah batas delapan. Panggilan MCP hanya ke alamat yang diumumkan tugas |
| carbon.mbt, model.mbt, instructions.mbt | Chat Completions dari lingkungan, riwayat dibatasi, catatan sumber, gambar, token, backoff, batas waktu | Maksimum 220 percobaan default, 800 ribu token output tercatat, maksimum empat retry sementara. Respons terpotong dibuang. Tidak ada alat hosted |
| actions.mbt | Inventaris, kutipan sumber, deklarasi jalur, perubahan terurut, pemulihan | Pencocokan jalur literal bersifat heuristik. Model harus menemukan sendiri nama dan struktur arsip dari instruksi atau dokumen |
| design.mbt, units.mbt | Ekspresi berdimensi, perbandingan kandidat terhadap setiap skenario, margin, pemeriksaan identitas syarat | Kombinasi diskret terbatas, tanpa klaim optimum global. Kebenaran referensi sumber dan kelengkapan daftar tetap memerlukan uji |
| kernels.mbt, geometry.mbt | Sistem linear, akar, interpolasi, integrasi, beban, penurunan tanah, saluran, listrik, panas, hidraulika, GCI, NPV, CPM, jarak dan rute ortogonal | Model penyaringan dengan asumsi sederhana. Rute menggunakan kotak sejajar sumbu yang diperbesar. Tidak otomatis memeriksa seluruh kode teknik, tikungan atau geometri IFC umum |
| graphics.mbt, archive.mbt, sheet.mbt, zip.mbt | Cuplikan PDF dan citra, memo PDF/DOCX, PNG, XLSX dengan cache aritmetika, ZIP dan CRC | Fungsi worksheet hanya aritmetika dan SUM, MIN, MAX, AVERAGE rentang numerik satu sheet. ZIP klasik hingga 2.000 entri dan 48 MB hasil dekompresi |
| delivery.mbt, publish.mbt | Pengikatan nilai, deteksi dependensi usang, staging, SHA-256, pembacaan ulang, verifikasi member, pemulihan | Pergantian atomik per berkas. Pembatalan di tengah batch dapat menyisakan campuran versi, yang tidak boleh diklaim selesai |
| harness_wbtest.mbt | Uji deterministik MoonBit untuk komputasi, penolakan input, format dan protokol | Tidak menggantikan grader resmi |

Berkas yang dibuat langsung oleh alat di kontainer dapat diterima lewat adopt setelah diperiksa. Jalur ini tidak memiliki ikatan nilai otomatis. Gunakan alat tugas untuk template kompleks, solver khusus, formula yang belum didukung atau file besar. Output perintah selalu merupakan data tidak tepercaya. Pembatasan sederhana di exec tidak membentuk sandbox tersendiri. Isolasi tetap bergantung pada evaluator PLE. Jangan menjalankan perintah model secara langsung di host.

## Audit Aurexis

Repositori [ZanderoDev/Aurexis-Harness](https://github.com/ZanderoDev/Aurexis-Harness/tree/7d22d0fa64b87786a2b1d504428edd4d998e2c76) diklon dan 90 uji lokal dijalankan, semuanya lulus. Hasil ini tidak mengukur kemampuan menyelesaikan PLE.

| Temuan dari source | Dampak dan keputusan |
|---|---|
| submission.yaml baris 1–6 memilih gateway openai-compatible dan model_base_url. Tidak ada LICENSE atau artifacts/ di root commit | Konfigurasi hanya untuk lokal. Pilih model yang muncul di kedua daftar resmi, tanpa URL khusus. Gunakan Apache-2.0 dan ekspor asli saat evaluasi tersedia |
| serve.py sekitar baris 1965 menjalankan runtime.solve. Fungsi solve lama dan prompt historis bukan jalur aktif | Hindari dua pengendali dan asumsi berdasarkan README. Gunakan satu alur per koneksi |
| taskbridge.py identik dengan sampel Python PLE. vision.py mendukung pembacaan piksel dan crop. runtime.py baris 284–425 memeriksa regular file, ZIP, dan perubahan hash | Pertahankan perilaku penting melalui implementasi baru MoonBit. Periksa bytes dan struktur, serta hitung hasil yang dapat diuji secara deterministik |
| runtime.py baris 654–660 mengambil snapshot sebelum audit berikutnya. Model juga menyusun required_check_ids dan audit_command | Cadangan bisa terambil sebelum sah. Pada tahap numerik, kelayakan dihitung ulang atas data yang sama dan snapshot templat bisa dibangun ulang. Pengujian model saja tidak membuktikan cakupan |
| Batas putaran, beberapa batas audit, token total dan stall disetel 0 pada manifest. Nilai 0 menonaktifkan beberapa penghentian, walau ada penjaga pengulangan dan deadline | Batasi percobaan, panggilan ulang, ukuran riwayat dan waktu. Kirim done segera saat cancel |
| edt_kernels.py dan edt_tools memuat banyak fungsi khusus serta CLI terpisah | Ganti dengan perhitungan yang bisa dikomposisikan dan diuji dari tindakan agen. Belum ada paritas semua fungsi lama, antara lain LP simplex, statistik Student-t, analisis lengkap IFC dengan rotasi, validator LES, dukungan Excel lintas sheet dan sebagian model disiplin khusus |

## Pembanding dan pembuktian

Contoh resmi [plan-verify](https://github.com/google-research/ple/tree/main/sample_submissions/plan-verify) membagi pekerjaan antara perencana, pelaksana, dan pemeriksa. Contoh [node-protocol](https://github.com/google-research/ple/tree/main/sample_submissions/node-protocol) menunjukkan penggunaan relay. Pembeda AuraZan adalah hubungan yang dijalankan sebagai kode antara kasus terburuk, hasil terpilih dan pembuatan ulang lintas format. Bila input berubah, agen tidak perlu mengingat setiap tempat angka berada. Ini mencegah satu jenis kegagalan dalam uji sintetis. Belum ada bukti bahwa mekanisme ini unik di seluruh peserta atau menaikkan rata-rata skor.

Paper PLE v2 bagian 5 menunjukkan pengaruh model besar dan variasi tinggi per tugas. Untuk membandingkan, gunakan versi dataset, batas waktu, model, judge dan kuota yang sama. Buat salinan terpisah untuk baseline dan eksperimen agar artifact kandidat akhir tetap bersih.

1. Bandingkan plan-verify resmi dengan AuraZan lengkap. Jalankan kembali dengan instruksi yang menghilangkan penggunaan study, lalu dengan penerbitan tanpa pengikatan nilai. Catat perubahan instruksi dan commit setiap varian.
2. Jalankan seluruh 29 tugas pada dua keluarga model, misalnya Gemini 4 Carbon dan Claude Opus 5.5, satu manifest per run. Untuk ablation anggaran, atur AURAZAN_TURNS sebagai string di env manifest salinan eksperimen. Uji 40, 100, 220. Biaya model lokal dapat signifikan. Jangan mencampur hasil per tugas dari konfigurasi berbeda.
3. Catat selisih skor berpasangan, skor nol, path salah, gagal syarat keras, konflik satuan/revisi, kesalahan format, kualitas bukti, runtime, panggilan dan token termasuk cache. Gunakan percobaan ulang untuk mengukur variasi. Pisahkan kegagalan infrastruktur dari kegagalan agen.
4. Sajikan hasil nyata, termasuk ide yang gagal dan satu contoh jejak kerja dibandingkan alur insinyur. Data simulasi lokal tidak boleh mengisi grafik dev.

## Kontrak teknis dan administratif

Kaggle mengendalikan kelayakan, tenggat dan peringkat. Halaman Kaggle yang dibuka menampilkan 14 model pada tabel terbaru, sementara beberapa kalimat lama menyebut 11 dan kit pada commit ini memvalidasi 12. Gemini 4 Carbon ada di keduanya. Kaggle menyebut serve.py dan harness.py dalam syarat unggahan, sedangkan kit menerima bahasa apa pun. Kedua nama tersedia sebagai peluncur kompatibilitas yang dapat dijalankan sesudah build. Model pengembangan alternatif diperbolehkan Kaggle bila diungkapkan, tetapi entry ini sengaja menolak konfigurasi runtime selain model google-cloud yang dideklarasikan.

- Satu submission per tim, maksimal lima orang. Data kompetisi terbatas. Jangan membagikan sumber data atau kode privat lintas tim. Tidak ada jawaban hard-coded, akses ke grader, reuse artifact saat install/runtime, penyamaran tool hosted, atau kredensial dalam repo. Kode Apache-2.0 dan dokumentasi CC BY 4.0 dipilih agar sesuai ketentuan pemenang.
- Build Debian bookworm linux/amd64, maksimal 30 menit. Hanya /opt/harness terbawa, 2 GiB terkompresi dan 8 GiB terbuka. Repo termasuk riwayat sampai 1 GiB. Serve UID 1000, root read-only, 2 CPU, 4 GB RAM, 512 proses dan masing-masing 1 GB untuk HOME dan /tmp. Harus menerima koneksi pada 0.0.0.0 dan PORT dalam 120 detik. Egress hanya proksi ke model. Task terpisah tanpa internet, hingga enam jam, gunakan limits aktual.
- WebSocket teks UTF-8, satu objek JSON sampai 16 MiB. Perintah maksimal 600 detik, keluaran standar 100.000 byte, transfer 10 MB per permintaan, id unik sampai 128 karakter. Batas 20 frame cacat. Cancel menyisakan hingga 10 detik untuk pesan penutup. Tidak ada panggilan baru setelah cancel. Deliverable host maksimum 1 GiB per file dan 4 GiB total, dengan batas ekspor dev yang lebih kecil.
- Hasil dev dalam folder artifacts/ tanpa LFS, symlink atau arsip pembungkus. Sertakan manifest.json, metadata Git hasil kit, folder ID tugas, final_message.md serta files/ yang mencerminkan path tanpa garis miring awal. deleted.txt dan trajectory.json opsional, trajectory tidak dinilai. Maksimum 95 MiB per file, 256 MiB dan 2.000 deliverable per tugas, 512 MiB dan 10.000 file keseluruhan. Pesan akhir sampai 1 MiB. Manifest tidak diedit. Tidak adanya seluruh artifact yang layak membuat entry ditolak. Sebagian tugas hilang berarti nol pada tugas tersebut.
- Stage 1 mensyaratkan pemeriksaan kit dan artifact. Satu Writeup yang benar-benar disubmit, paling banyak 2.000 kata, gambar sampul Media Gallery, diagram arsitektur, grafik skor terhadap biaya, serta rincian kegagalan 29 tugas. URL GitHub di Project Links dan SHA 40 karakter di bagian atas. Repo privat memerlukan aplikasi ple-submission dan harus dipublikasikan saat penutupan. Beri tahu model dan judge yang digunakan. Bobot analisis kegagalan 25, penalaran teknik 25, generalisasi lintas model 15, efisiensi 20, dan penyajian 15. Penyaringan awal dapat memakai subset tersembunyi.
- Seratus finalis maju ke Stage 2. Penyelenggara menilai ulang artifact dan dapat mengulang sampel dev untuk reproduksibilitas. Tiga run independen pada 56 tugas tersembunyi menghasilkan 168 percobaan per finalis. Syarat hadiah meliputi mean setidaknya 0,138 dan berada di frontier Pareto skor terhadap biaya rata-rata. Peringkat berdasarkan mean di frontier, seri diputuskan oleh nilai Writeup lalu waktu pengiriman lebih awal. Tenggat yang terlihat adalah 5 Januari 2027 pukul 23.59 UTC, yaitu 6 Januari 2027 pukul 06.59 WIB. Periksa kembali timeline saat akan mengirim.

## Sumber primer

- [Kaggle Overview, Evaluation, Submission Requirements dan Timeline](https://www.kaggle.com/competitions/physical-engineerings-last-exam) dan [Rules](https://www.kaggle.com/competitions/physical-engineerings-last-exam/rules), dibaca melalui halaman interaktif.
- [Google Research PLE pada commit pemeriksaan](https://github.com/google-research/ple/tree/40357c967e22240509792623c54ffd4a61e044d3), khususnya [rules](https://github.com/google-research/ple/blob/main/docs/rules.md), [protocol](https://github.com/google-research/ple/blob/main/docs/protocol.md), [models](https://github.com/google-research/ple/blob/main/docs/models.md), [kit](https://github.com/google-research/ple/blob/main/kit/README.md), [artifacts](https://github.com/google-research/ple/blob/main/docs/artifacts.md) dan [eval](https://github.com/google-research/ple/blob/main/eval/README.md).
- Han dkk., [PLE, arXiv 2610.30537v2](https://arxiv.org/html/2610.30537v2), terutama bagian 3–5 dan lampiran A–B.
- [Dokumentasi MoonBit](https://docs.moonbitlang.com/en/latest/), bagian proyek, FFI dan pengujian. Versi yang dipakai dipatok dalam install.sh.

