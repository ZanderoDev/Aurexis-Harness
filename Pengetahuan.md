# DOKUMEN PENGETAHUAN & PANDUAN STRATEGIS: MEMBANGUN SOTA HARNESS (EDT COMPILER) UNTUK PLE BENCHMARK (KAGGLE / PHYSICAL-ENGINEERING'S LAST EXAM)

Dokumen ini merupakan referensi rekayasa komprehensif yang menyatukan data empiris dari paper resmi [PLE: Physical-Engineering's Last Exam (arXiv:2610.30537v1)](https://arxiv.org/html/2610.30537v1), aturan evaluasi [Kompetisi Kaggle PLE](https://www.kaggle.com/competitions/physical-engineerings-last-exam), kontrak teknis [Claude Opus 5.5 API](https://www.orcarouter.ai/fr/blog/claude-opus-5-5-api), audit baris-demi-baris atas kode sumber resmi [google-research/ple (`ple-main.zip`)](https://github.com/google-research/ple), serta paradigma baru **Evidence-Driven Executable Digital Twin (EDT) Compiler** hasil sintesis matematis bersama **GPT-6 Astra** ([OpenAI GPT-6 Astra](https://openai.com/index/gpt-6-astra/), [ARC-AGI-3 Report](https://arcprize.org/blog/astra)).

## DAFTAR ISI

1. **Analisis Empiris PLE Benchmark & Bedah Kegagalan (Failure Modes)**

2. **Audit Matematis Mendalam: Mengapa Strategi Agen Konvensional Gagal?**

3. **Paradigma Baru SOTA: *Evidence-Driven Executable Digital Twin (EDT) Compiler***

4. **Kalibrasi Margin Adaptif (**$\delta_k^*$**), Sensitivitas Diskret (**$\widehat{\lambda}_k$**), & Verifikasi Fisika (3D Clash / CFD GCI)**

5. **Teori Kontrol Token-Waktu Optimal (*Bellman Fractional VoI Policy*) & Ekonomi Prompt Caching**

6. **Karakteristik API Claude Opus 5.5 & Audit Kritis `ple-main.zip` (`taskbridge.py`, `kit/check.py`, `dev_set.yaml`)**

7. **Audit 7 Bug Implementasi pada Draf Mentah & Solusi Perbaikannya di `serve.py` Produksi**

8. **Matriks Pemisahan Klaim: Properti Terbukti vs Hipotesis Eksperimen (Panduan Ablasi Stage 1 Writeup)**

## 1. ANALISIS EMPIRIS PLE BENCHMARK & BEDAH KEGAGALAN (FAILURE MODES)

### 1.1. Status Quo Leaderboard & Distribusi Skor Resmi

Berdasarkan Tabel 3 dan Tabel 5 pada paper resmi [PLE: Physical-Engineering's Last Exam (arXiv:2610.30537v1)](https://arxiv.org/html/2610.30537v1) yang mengevaluasi 14 model *frontier* di bawah 7 *agent harnesses* publik pada 85 tugas rekayasa:

* **Konfigurasi Peringkat #1**: **Claude Opus 5.5** di dalam *Claude Code* meraih skor rata-rata tertinggi **50.6%** (median skor tugas **43.5%**, rata-rata waktu **63 menit**, konsumsi **27.0 juta token**, dan biaya **\$17.18 per tugas**).

* **Perbandingan Lintas Model (Best Harness per Model)**:

  * **Claude Opus 5.5**: **50.6%** (*Claude Code*, \$17.18/tugas) dan **49.9%** (*OpenHands*, \$14.82/tugas).

  * **GPT-6 Astra**: **48.3%** (*Codex*, \$9.15/tugas).

  * **Claude Sonnet 5.5**: **45.2%** (*Antigravity*).

  * **Gemini 4 Argon**: **43.2%** (*Claude Code*, \$8.21/tugas; rentang 40.2%–43.2% di 4 *harness* utama).

  * **Claude Opus 5**: **42.6%** (*Antigravity*).

  * **Claude Fable 5**: **34.9%** (*Claude Code*).

  * **Grok 4.7**: **32.0%** (*Grok Build*).

  * **Gemini 3.8 Flash**: **28.2%** (*Claude Code*, \$2.55/tugas — mempertahankan 56% skor puncak dengan 15% biaya).

  * **GLM 5.2**: **25.3%** (*Codex*).

  * **Gemini 3.1 Pro**: **14.2%** (*Hermes*).

  * **Model Open-Weight Lainnya** (*Qwen3 Coder 480B*, *Kimi K2 Thinking*, *MiniMax M2*, *Llama 4 Maverick*): Seluruhnya berada **di bawah 7%** (antara 0.7% hingga 6.2%).

* **Rentang Skor Claude Opus 5.5 Lintas 7 Harness (Tabel 3 [arXiv:2610.30537v1](https://arxiv.org/html/2610.30537v1))**:

  * *Claude Code*: **50.6%** (\$17.18/tugas, 11 dari 255 *run* bernilai 0%).

  * *OpenHands*: **49.9%** (\$14.82/tugas, 6 dari 255 *run* bernilai 0%).

  * *Codex*: **49.3%** (\$35.15/tugas, 15 dari 255 *run* bernilai 0%).

  * *Hermes Agent*: **48.6%** (8 dari 255 *run* bernilai 0%).

  * *Google Antigravity*: **48.4%** (7 dari 255 *run* bernilai 0%).

  * *OpenCode*: **47.4%** (\$12.53/tugas, 12 dari 255 *run* bernilai 0%).

  * *Pi Coding Agent*: **47.3%** (\$13.33/tugas, 16 dari 255 *run* bernilai 0%).

* **Tingkat Kesulitan per Disiplin (Claude Opus 5.5 di Claude Code)**:

  * *Civil Engineering* (18 tugas: 10 *expert*, 8 *co-authored*): **69.9%** (paling tinggi).

  * *Electrical Engineering* (27 tugas: 15 *expert*, 12 *co-authored*): **50.7%**.

  * *Structural Engineering* (10 tugas: semuanya *co-authored*): **46.6%**.

  * *Mechanical Engineering* (30 tugas: 19 *expert*, 11 *co-authored*): **40.5%** (paling sulit karena melibatkan konvergensi *mesh* CFD/LES, koordinasi rute 3D MEP bebas tabrakan, dan optimasi biaya siklus hidup 25 tahun).

### 1.2. Dua Rezim Kurasi & Penilaian di PLE

Berdasarkan Bagian 3.1, 3.2, dan Tabel 2 [arXiv:2610.30537v1](https://arxiv.org/html/2610.30537v1) serta `eval/dev_set.yaml` di [google-research/ple](https://github.com/google-research/ple), PLE terbagi menjadi dua rezim penilaian:

| Karakteristik | Rezim 1: *Expert-Authored Tasks* | Rezim 2: *Co-Authored Tasks* | 
| ----- | ----- | ----- | 
| **Jumlah Tugas** | **44 tugas** (rata-rata 31 menit, 15.6M token di Opus 5.5) | **41 tugas** (rata-rata 97 menit, 39.3M token di Opus 5.5) | 
| **Ukuran & Format Korpus** | Rata-rata **62.8 file** (**3.0 MB**/tugas): 51.6% PDF, 25.2% XLSX/CSV, 22.4% DOCX/EML | Rata-rata **58.7 file** (**38.1 MB**/tugas — 12.6x lebih besar): PDF, XLSX, ditambah **12.9% CAD/BIM (`.dxf`, `.dwg`, `.ifc`)**, 7.1% skematik, 2.5% portal web & kode | 
| **Jumlah Deliverable** | Rata-rata **1.1 file**/tugas (77.6% laporan `.docx`/`.md`, 12.2% `.xlsx`, 10.2% CAD) | Rata-rata **4.9 file**/tugas (62.5% jadwal/kalkulasi `.xlsx`/`.csv`/`.json`, 21.0% spesifikasi, 13.0% CAD/BIM `.dxf`/`.ifc`) | 
| **Metode Penilaian (Grader)** | **Weighted Binary Rubric** (rata-rata 21.4 item/tugas, bobot 1–10) yang dinilai oleh **LLM Judge (`claude-opus-5-5`)**; membaca file deliverable **dan `final_message`** | **Executable Verifier (`s = 0.4p + 0.6 G O'`)** di luar kontainer (37 tugas) + 4 tugas *all-or-nothing spatial gate* (MEP & Site Design); 12 tugas menyertakan 3–6 item naratif *soft constraint* via LLM Judge | 

## 2. AUDIT MATEMATIS MENDALAM: MENGAPA STRATEGI AGEN KONVENSIONAL GAGAL?

### 2.1. Mengapa $p(x)$ Tinggi (91%) Tidak Berarti $G(x) = 1$ (41.3%)?

Pada Rezim 2 (*Co-Authored Tasks*), persamaan skor per item *deliverable* adalah ([docs/rules.md](https://github.com/google-research/ple/blob/main/docs/rules.md)):

$$
s(x) = 0.4\,p(x) + 0.6\,G(x)\,O'(x)
$$

di mana:

$$
p(x) = \frac{1}{M}\sum_{j=1}^{M} \mathbb{I}[g_j(x) \le 0], \qquad G(x) = \prod_{k=1}^{M_H} \mathbb{I}[h_k(x) \le 0] \in \{0, 1\}, \qquad O'(x) = \operatorname{clip}\!\left(\frac{c_{\text{bound}}/c(x) - O_{\text{naive}}}{1 - O_{\text{naive}}},\, 0,\, 1\right)
$$

Untuk $M_H$ *hard constraints* dengan probabilitas kegagalan individual $q_k$:

$$
P(G = 1) = P\left(\bigcap_{k=1}^{M_H} \{h_k(x) \le 0\}\right) \approx \prod_{k=1}^{M_H} (1 - q_k)
$$

Bahkan dengan tingkat kegagalan per *constraint* yang tampak sangat kecil ($q_k = 0.03$ atau 97% aman) pada $M_H = 20$ syarat keras, peluang lolos gerbang konjungtif adalah $P(G = 1) \approx 0.97^{20} = \mathbf{0.543}$. Jika terjadi korelasi kegagalan akibat satu kesalahan konversi satuan, transformasi koordinat, atau revisi dokumen yang keliru, peluang $P(G=1)$ jatuh ke **41.3%** seperti yang tercatat di [paper arXiv:2610.30537v1](https://arxiv.org/html/2610.30537v1).

### 2.2. Lima Celah Fatal pada Pendekatan Pre-Indexer & Buffer Konvensional

Berdasarkan analisis formal bersama GPT-6 Astra, pendekatan naif memiliki 5 titik kegagalan matematis:

1. **Pre-Indexer Biasa Bukan *Sufficient Statistic***: Jika pre-indexer hanya memetakan file mentah ke potongan teks pendek $\mathcal{I} = \phi(\mathcal{F})$, maka dua korpus berbeda dapat menghasilkan indeks identik ($\phi(\mathcal{F}_1) = \phi(\mathcal{F}_2)$) padahal solusinya berbeda ($f(\mathcal{F}_1) \neq f(\mathcal{F}_2)$). Ponadto, urutan revisi dokumen **bukan *total order* berdasarkan tanggal**, melainkan **partial order (**$d_i \prec d_j$**)** berdasarkan cakupan (*scope*) dan otoritas: sebuah *addendum* atau email koreksi sering kali hanya menggantikan satu detail gambar atau satu zona tanpa membatalkan seluruh dokumen induk.

2. **Silent Semantic Drift antara Spesifikasi, Gambar, dan Rumus Spreadsheet**: Ketidaksinkronan sering terjadi ketika:

   $$
   \text{Specification (PDF)} \not\equiv \text{Drawing (DXF/PDF)} \not\equiv \text{Spreadsheet Formula (XLSX)}
   $$

   Misalnya, file `.xlsx` memiliki formula baru `<f>` tetapi *cached value* `<v>` di dalamnya masih menyimpan angka lama sebelum revisi. Mengambil nilai berdasarkan `last(v_i)` akan menghasilkan angka yang salah.

3. **Discrete Infeasibility akibat *Uniform Interior-Point Buffer***: Ruang keputusan rekayasa bersifat campuran (*mixed-integer / combinatorial*):

   $$
   x \in \mathcal{X}_{\text{mixed}} = \mathbb{R}^n \times \mathbb{Z}^m \times \{0, 1\}^q \times \mathcal{X}_{\text{geometry}}
   $$

   Menerapkan *buffer* kontinu pukul rata $h_k(x) \le (1-\delta)B_k$ pada domain diskret dapat mengakibatkan:

   * **Lonjakan Biaya Diskret**: Jika ukuran kabel katalog adalah $D = \{10, 16, 25\}\text{ mm}^2$ dan batas minimum $B = 16$, *buffer* 10% ($x \ge 17.6$) membuang solusi $16\text{ mm}^2$ yang sah dan memaksa pemilihan $25\text{ mm}^2$, menghancurkan skor objektif $O'$.

   * **Kekosongan Himpunan Feasible (**$\mathcal{F}_\delta = \varnothing$**)**: Jika pilihan rute diskret memiliki *clearance* $D = \{9.8, 10.0, 10.2\}\text{ cm}$ dengan batas $x \le 10.0$, memperketat 3% menjadi $x \le 9.7$ membuat seluruh solusi *feasible* hilang ($\mathcal{F}_\delta = \varnothing$ padahal $\mathcal{F}_0 \neq \varnothing$).

4. **Non-Eksistensi Turunan KKT Klasik pada Domain Diskret**: Pada pemilihan katalog diskret atau perubahan topologi rute, fungsi nilai optimal $c^*(B)$ bersifat *piecewise constant* atau *discontinuous*, sehingga turunan klasik $\lambda_k = -\partial c^* / \partial B_k$ **tidak ada (**$\not\exists$**)** pada titik lompatan katalog.

5. **Kehilangan Bukti Akibat Pemotongan Output Statis (*Static Head/Tail Truncation*)**: Jika output tool memiliki $N$ baris dan hanya $K$ baris ujung yang disimpan ($o' = \operatorname{head}_a(o) + \operatorname{tail}_b(o)$), sedangkan *critical failure witness* berada di bagian tengah log, maka $o' \not\ni \text{critical failure}$ dengan peluang kehilangan informasi $P(\text{miss}) = 1 - K/N$.

## 3. PARADIGMA BARU SOTA: *EVIDENCE-DRIVEN EXECUTABLE DIGITAL TWIN (EDT) COMPILER*

Untuk melampaui *agent loop* konvensional (`Planner -> Worker -> Verifier`), *harness* kita mengubah peran LLM dari "agen percakapan yang menebak langkah selama 80 giliran" menjadi **Compiler dari Executable Engineering Digital Twin (EDT)**:

$$
\boxed{\text{Corpus } \mathcal{F} \longrightarrow \text{Evidence Graph } G_E \longrightarrow \text{Typed Engineering IR } \mathcal{I} \longrightarrow \text{Constraint Compiler } \mathcal{C} \longrightarrow \text{Executable Twin } \mathcal{T} \longrightarrow \text{Proof-Carrying Commit}}
$$

### 3.1. State Formal & Evidence Ledger Ber-Provenance

State sistem pada langkah $t$ didefinisikan sebagai tupel:

$$
Z_t = (E_t, \mathcal{I}_t, C_t, X_t, A_t, W_t, \tau_t, \$_t)
$$

di mana:

* $E_t$ **(Immutable Evidence Ledger)**: Setiap klaim numerik atau aturan disimpan sebagai objek bertipe lengkap:

  $$
  e_i = (v_i,\ u_i,\ \pi_i,\ \rho_i,\ \kappa_i,\ \chi_i)
  $$

  dengan nilai $v_i$, satuan $u_i$, *provenance* spesifik $\pi_i = (\text{file}, \text{page/sheet}, \text{cell/entity\_id}, \text{scope})$, status revisi/otoritas $\rho_i$, tingkat keyakinan ekstraksi $\kappa_i$, dan SHA-256 *content hash* $\chi_i$.

* **Resolusi Konflik Berbasis Partial Order**: Jika terdapat klaim yang saling bertentangan ($q_a \neq q_b$) untuk entitas $e$, nilai yang berlaku ditentukan melalui urutan parsial:

  $$
  v^*(e) = \operatorname*{arg\,max}_{v_i} \Big[ \operatorname{authority}(v_i),\ \operatorname{scope\_match}(v_i, e),\ \operatorname{explicit\_supersession}(v_i),\ \operatorname{revision\_precedence}(v_i) \Big]
  $$

* $\mathcal{I}_t$ **(Typed Engineering IR)**: Representasi perantara $\mathcal{I} = (V, D, U, E, H, S, \Pi, \Gamma)$ yang memuat variabel $V$, domain diskret/kontinu $D$, aturan dimensi satuan $U$, persamaan $E$, *hard constraints* $H$, *soft constraints/objectives* $S$, graf *provenance* $\Pi$, dan predikat verifikasi $\Gamma$.

* $W_t$ **(Verification Witnesses & Proof-Carrying State)**: Snapshot *Last-Known-Good (LKG)* tidak boleh hanya berupa salinan file buta, melainkan **Proof-Carrying State**:

  $$
  \mathsf{State}_{\text{LKG}} = \big(x,\ \text{input\_hashes},\ \text{constraint\_witnesses } W_t,\ \text{solver\_status},\ \text{artifact\_hashes}\big)
  $$

  Transisi menuju `COMMIT` hanya sah apabila gerbang bukti keras terpenuhi: $G_{\text{hard}}(W_t) = \prod_{k \in H} \mathbb{I}[w_k = \text{PASS}] = 1$.

## 4. KALIBRASI MARGIN ADAPTIF ($\delta_k^*$), SENSITIVITAS DISKRET ($\widehat{\lambda}_k$), & VERIFIKASI FISIKA

### 4.1. Dekomposisi 4 Komponen Margin Ketidakpastian

Jangan menyatukan seluruh ketidakpastian ke dalam satu skalar global $\delta$. Untuk setiap *hard constraint* $k$, definisikan margin total:

$$
m_k = m_k^{\mathrm{num}} + m_k^{\mathrm{model}} + m_k^{\mathrm{extract}} + m_k^{\mathrm{quant}}
$$

di mana:

* $m_k^{\mathrm{num}}$: toleransi pembulatan numerik dan *floating-point*,

* $m_k^{\mathrm{model}}$: ketidakpastian bentuk model/aproksimasi rumus ($\sigma_k$),

* $m_k^{\mathrm{extract}}$: ketidakpastian pembacaan grafik/dokumen,

* $m_k^{\mathrm{quant}}$: efek kuantisasi akibat pilihan katalog diskret.

### 4.2. Sensitivitas Beda Hingga Diskret ($\widehat{\lambda}_k$) & Alokasi *Risk Budget*

Karena turunan klasik tidak ada pada katalog diskret, sensitivitas harga bayangan (*shadow price*) dihitung menggunakan **Finite-Difference Sensitivity over Feasible Alternatives**:

$$
\widehat{\lambda}_k = \frac{c^*(B_k - \Delta_k) - c^*(B_k)}{\Delta_k}, \qquad \Delta_k \in \mathcal{D}_k = \big\{\Delta : \mathcal{X}(B_k - \Delta) \neq \varnothing\big\}
$$

Untuk himpunan *hard constraints* $H$ dengan total anggaran risiko kegagalan $\sum_{k \in H} \alpha_k \le \varepsilon$, alokasi margin optimal menyelesaikan:

$$
\min_{\delta, \alpha} \sum_{k \in H} \widehat{\lambda}_k B_k \delta_k \quad \text{dengan syarat} \quad \delta_k B_k \ge z_{1-\alpha_k}\sigma_k + e_k,\quad \sum_{k \in H} \alpha_k \le \varepsilon,\quad \delta_k \in \mathcal{D}_k
$$

* **Interpretasi Operasional**: Constraint yang *murah* ($\widehat{\lambda}_k \approx 0$) diberi margin keamanan besar; constraint yang *mahal* ($\widehat{\lambda}_k$ tinggi) dikalibrasi secara ketat pada kandidat katalog diskret terdekat yang terbukti *feasible* ($\mathcal{X}(\delta_k) \neq \varnothing$).

### 4.3. Verifier Khusus Geometri 3D (IFC/DXF) & Konvergensi Mesh CFD/LES

1. **3D Spatial Routing & IFC Clash Verification**:

   * Pengecekan *Axis-Aligned Bounding Box* ($\operatorname{AABB}(A_i) \cap \operatorname{AABB}(A_j) = \varnothing$) hanya digunakan sebagai *broad-phase filter* karena menghasilkan *false positive* tinggi pada objek miring/bersudut.

   * Tahap *narrow-phase* wajib menerapkan matriks transformasi penempatan global $T_i$ dan normalisasi satuan ke atas geometri lokal $S_i$, lalu memverifikasi jarak bersih minimum terhadap tabel *clearance* kode $c_{ij}$:

     $$
     d\big(T_i S_i,\ T_j S_j\big) \ge c_{ij} + \epsilon_{\text{geom}}, \qquad \sigma_{\text{geom}}^2 = \sigma_{\text{unit}}^2 + \sigma_{\text{transform}}^2 + \sigma_{\text{mesh}}^2 + \sigma_{\text{kernel}}^2
     $$

   * Setiap potensi benturan harus menghasilkan sertifikat $\mathsf{ClashWitness} = (\text{GUID}_1, \text{GUID}_2, T_1, T_2, d_{\min}, V_{\text{intersect}}, \text{classification})$.

2. **CFD/LES Mesh Convergence & Grid Convergence Index (GCI)**:

   * Satu nilai residual yang kecil tidak menjamin konvergensi fisik. Untuk *Quantity of Interest* $Q$ pada barisan *mesh* $m_1 \prec m_2 \prec m_3$ dengan rasio penghalusan $r$ dan orde konvergensi $p$, verifier harus mengevaluasi ekstrapolasi Richardson dan **Grid Convergence Index (GCI)**:

     $$
     Q_{\mathrm{ext}} \approx Q_3 + \frac{Q_3 - Q_2}{r^p - 1}, \qquad GCI_{23} = F_s \frac{\vert{}Q_3 - Q_2\vert{}}{\vert{}Q_3\vert{}(r^p - 1)} \le \tau_Q
     $$

   * Sertifikat CFD wajib memeriksa 5 syarat sekaligus: (i) $GCI_{23} \le \tau_Q$, (ii) keseimbangan massa/energi $\vert{}\sum \dot{m}_{\text{in}} - \sum \dot{m}_{\text{out}}\vert{} \le \tau_C$, (iii) konvergensi residual $R_i \le \tau_R$, (iv) kompatibilitas $y^+$ dinding, dan (v) stasioneritas statistik untuk simulasi LES.

## 5. TEORI KONTROL TOKEN-WAKTU OPTIMAL (*BELLMAN FRACTIONAL VoI POLICY*) & EKONOMI PROMPT CACHING

### 5.1. Struktur Biaya Claude Opus 5.5 & *Stateless Prefix-Forking*

Berdasarkan tarif resmi [Claude Opus 5.5 API](https://www.orcarouter.ai/fr/blog/claude-opus-5-5-api) dan fungsi pelaporan `session.usage` di `ple-main.zip`:

$$
C(a) = 4\cdot 10^{-6}\,I_a + 5\cdot 10^{-6}\,W_a + 0.2\cdot 10^{-6}\,R_a + 20\cdot 10^{-6}\,O_a \quad (\text{dalam USD})
$$

di mana $I_a$ adalah token input reguler (\$4.00/MTok), $W_a$ adalah *5-minute cache write* (\$5.00/MTok), $R_a$ adalah *cache read* (**\$0.20/MTok — diskon 95%**), dan $O_a$ adalah token output + *thinking* (\$20.00/MTok).

**Keunggulan Arsitektur *Stateless Prefix-Forking***: Alih-alih memelihara satu rantai percakapan panjang $80$ giliran yang rentan terkena mutasi `compact()`/`shorten()` (seperti di `custom-openai/serve.py` baris 1685 yang merusak *cache prefix* pada 150k token) atau gagal akibat hilangnya `thinking_blocks` bertanda tangan, kita mengunci **Immutable Prefix** $P = (m_0, m_1)$:

* $m_0$: System Protocol EDT Compiler (`cache_control: {"type": "ephemeral"}`),

* $m_1$: Task Instruction + Canonical Deterministic Manifest + MCP Capability Summary (`cache_control: {"type": "ephemeral"}`).

Setiap fase kompilasi, sintesis, verifikasi, dan perbaikan dipanggil dengan pesan `messages = list(P) + [phase_context_user_msg]`. Dengan pola ini:

1. $P$ **100% bebas mutasi** sepanjang siklus hidup tugas, sehingga rasio *Cache Hit* atas seluruh manifest dan instruksi tetap maksimal di setiap panggilan fase.

2. Tidak ada pesan `role: "assistant"` di tengah histori yang dikirim ulang, sehingga **risiko penolakan HTTP 400 akibat ketidakcocokan `thinking_blocks` menjadi nol mutlak**.

### 5.2. Kebijakan Penghentian Optimal (*Bellman Fractional Programming & Value of Information*)

Untuk mendominasi kurva **Stage 2 Performance-Cost Pareto Frontier** ([Aturan Kompetisi Kaggle PLE](https://www.kaggle.com/competitions/physical-engineerings-last-exam)), definisikan nilai utilitas *commit* pada state $s_t$ dengan sisa waktu $\ell_t$:

$$
V_{\mathrm{commit}}(s_t) = \frac{\mathbb{E}[S \mid s_t] - \kappa\,P(G = 0 \mid s_t)}{C_{\mathrm{total}}(s_t) + C_{\mathrm{commit}}}
$$

Untuk setiap kandidat aksi non-terminal $a \in \{\texttt{extract}, \texttt{resolve\_claim}, \texttt{synthesize}, \texttt{verify}, \texttt{repair}\}$, rasio **Value of Information (VoI)** terhadap biaya token dan waktu adalah:

$$
\mathrm{VoI}(a) = \frac{\mathbb{E}\big[V_{\mathrm{commit}}(s_{t+1}) \mid s_t, a\big] - V_{\mathrm{commit}}(s_t)}{C(a) + \omega\,T(a)}
$$

**Aturan Penghentian (*Optimal Stopping Rule*)**: Hentikan iterasi perbaikan dan langsung jalankan prosedur `PACKAGE -> COMMIT` segera setelah salah satu syarat berikut terpenuhi:

1. Seluruh *hard constraints* telah terverifikasi lulus ($G_{\text{hard}}(W_t) = 1$) dan $\max_{a} \mathrm{VoI}(a) \le 1$, ATAU

2. Sisa waktu kontainer menyentuh batas cadangan: $\ell_t \le T_{\mathrm{commit}} + T_{\mathrm{rollback}} + T_{\mathrm{reserve}}$ (dengan cadangan minimal 180 detik sebelum `agent_timeout_sec`).

## 6. KARAKTERISTIK API CLAUDE OPUS 5.5 & AUDIT KRITIS `ple-main.zip`

Berdasarkan kode sumber resmi di dalam `ple-main.zip` (`docs/models.md`, `kit/model_proxy/effort_default.py`, `kit/check.py`, `sample_submissions/taskbridge.py`, dan `eval/dev_set.yaml`), berikut adalah aturan sistem yang wajib dipatuhi oleh `serve.py`:

1. **Parameter yang Ditolak dengan HTTP 400 (`docs/models.md` baris 171–187 & `pi-opus/harness.py` baris 69–74)**:

   * Dilarang mengirim `temperature`, `top_p`, `top_k`, `budget_tokens`, `thinking: {"type": "disabled"}`, *forced* `tool_choice`, atau *prefilled assistant message*.

   * Dilarang mengirim parameter `web_search_options`, `mcp_servers`, atau tool bertipe `mcp` / `web_search` / `code_execution` ke endpoint LLM karena `kit/model_proxy/effort_default.py` (baris 80–116) langsung memblokirnya dengan HTTP 400.

2. **Tiga Uji Wajib pada `uv run python -m kit check` (`kit/check.py` baris 69–145 & 1719–1845)**:

   * **Tahap `smoke`**: Meminta pembuatan `/app/hello.txt` berisi `HELLO` dan keluar dengan pesan akhir tidak kosong (`if not o.final_message.strip(): warn`).

   * **Tahap `mcp`**: Meminta pemanggilan tool `secret_word` pada server MCP `apps` (`http://127.0.0.1:8000/mcp/`) dan menulis hasilnya ke `/app/mcp.txt`. **Perhatian Kritis (`kit/check.py` baris 1762)**: Evaluator memeriksa `if stage == "mcp" and not o.kinds.get("http"): problem = "... no request was an http request"`. Artinya, pemanggilan MCP **wajib** melalui `taskbridge.MCPClient` (yang mengirim frame WebSocket `{"type": "http"}`), bukan sekadar lewat perintah `curl` di dalam `bash`!

   * **Tahap `cancel`**: Mengirim tugas panjang (`LONG`) lalu membatalkannya pada detik ke-45 (`cancel_after=45`), dan memverifikasi bahwa `serve.py` mengirim frame `done` dalam waktu maksimal **10 detik (`protocol.CANCEL_GRACE_SEC`)**.

## 7. AUDIT 7 BUG IMPLEMENTASI PADA DRAF MENTAH & SOLUSI PERBAIKANNYA DI `serve.py` PRODUKSI

Saat mengaudit draf kode awal dari GPT-6 Astra terhadap kontainer `ple-main.zip`, ditemukan **7 bug implementasi fatal** yang kini telah diperbaiki sepenuhnya di dalam file `serve.py` produksi kita:

| No | Bug pada Draf Kode Mentah | Dampak Fatal Saat Dijalankan di PLE | Perbaikan di `serve.py` Produksi Kita | 
| ----- | ----- | ----- | ----- | 
| **1** | `roots = [r for r in roots if os.path.isdir(r)]` dijalankan di dalam `serve.py` | `serve.py` berjalan di **serve container**, sedangkan `/filesystem` dan `/app` berada di **task container**! Akibatnya `os.path.isdir("/filesystem")` bernilai `False` dan indexer gagal memindai korpus tugas. | Seluruh kandidat direktori dikirim ke `/tmp/edt_indexer.py` dan pengecekan `os.path.isdir()` dieksekusi di dalam **task container** via `session.exec()`. | 
| **2** | `_content_from_chunk()` mengembalikan `delta.get("reasoning_content")` saat `content` kosong | Monolog pikiran internal (*reasoning tokens*) tergabung ke dalam teks output utama, sehingga parser JSON `parse_json_response()` langsung crash (`JSONDecodeError`). | Akumulator `content` dan `reasoning` dipisahkan secara ketat; hanya `delta["content"]` yang di-parse sebagai JSON. | 
| **3** | `run_actions()` di kode kedua Astra hanya menerima `kind == "exec"` (tanpa aksi `mcp` via `MCPClient`) | Gagal pada uji `mcp` di `kit/check.py` (baris 1762) yang mewajibkan adanya request protokol `http` melalui `taskbridge.MCPClient`, serta gagal memanggil aplikasi MCP di tugas nyata. | `run_actions()` mendukung 4 jenis aksi eksplisit: `"exec"`, `"mcp"` (via `MCPClient.call_tool`), `"write_file"`, dan `"read_file"`. | 
| **4** | `INDEXER_CODE` hanya membaca 4 KB byte mentah (`raw.decode("utf-8")`) pada file `.pdf` dan `.xlsx` | Stream teks PDF hampir selalu terkompresi (*FlateDecode*), sehingga bacaan byte mentah hanya menghasilkan karakter sampah dan gagal melihat isi tabel/halaman PDF maupun multi-sheet XLSX. | `INDEXER_CODE` menggunakan `pypdf`/`pdfplumber` dan `openpyxl` (dengan fallback XML `<f>` vs `<v>` *drift detector* untuk `.xlsx` dan parser header `.ifc`/`.dxf`) ditambah fase **Deep Extraction** terarah. | 
| **5** | Tidak ada loop perbaikan eksekusi (hanya 1x `synthesis` + 1x `verification` tanpa menjalankan `repair_actions`) | Jika terdapat 1 error sintaks/satuan pada script pertama atau *hard constraint* gagal di verifier, perubahan perbaikan tidak pernah dieksekusi ke disk. | Mengimplementasikan **VoI-Gated Iterative Certification & Repair Loop** (hingga `MAX_REPAIR_ROUNDS = 4`) dengan pencadangan otomatis ke `/tmp/edt_lkg_backup/` setiap kali *hard gate* lulus. | 
| **6** | Hardcode `"max_tokens": 32000` tanpa `"stream_options": {"include_usage": True}` | Beberapa endpoint menolak `max_tokens` dan meminta `max_completion_tokens` (HTTP 400), serta tanpa `include_usage` metrik `cached_tokens` tidak terlapor ke evaluator. | `StreamExecutor` menyertakan `stream_options={"include_usage": True}` dan melakukan *auto-fallback* antara `max_completion_tokens` dan `max_tokens` jika menerima HTTP 400. | 
| **7** | `session.final_message` tidak diperbarui secara inkremental & tertimpa pesan generik saat `CancelledError` | Jika waktu habis pada menit ke-359, `taskbridge.py` mengirim `final_message` kosong/generik sehingga kehilangan seluruh skor pada 44 tugas *Rubric Judge* (`final_message: true`). | `session.final_message` diperbarui di setiap akhir fase dengan **Dual-Regime Engineering Summary** (narasi lengkap + tabel angka *Exact & Rounded* + register sitasi sumber), dan dipertahankan saat `CancelledError`. | 

## 8. MATRIKS PEMISAHAN KLAIM: PROPERTI TERBUKTI VS HIPOTESIS EKSPERIMEN (PANDUAN ABLASI STAGE 1 WRITEUP)

Gunakan matriks ini sebagai kerangka eksperimen pada 29 tugas dev set untuk menyusun laporan **Stage 1 Kaggle Writeup (100 Poin)**:

| Mekanisme di `serve.py` | Status Epistemik | Bukti Matematis / Protokol Pengujian Ablasi di Dev Set | 
| ----- | ----- | ----- | 
| **Stateless Prefix-Forking (**$P = (m_0, m_1)$ **Imutabel)** | **Terbukti Secara Kode & Matematika** | Menghilangkan 100% *cache invalidation* akibat pemotongan histori dan menghilangkan risiko HTTP 400 dari `thinking_blocks` yang hilang di tengah percakapan panjang. | 
| **Deteksi *Silent Semantic Drift* Formula `<f>` vs Nilai `<v>` pada `.xlsx`** | **Terbukti Secara Algoritmik** | Mengekstrak XML worksheet secara langsung untuk mendeteksi sel yang memiliki rumus aktif namun *cached value*-nya basi atau berbeda dari spesifikasi PDF. | 
| **Kompatibilitas Penuh `kit/check.py` (`smoke`, `mcp`, `cancel`)** | **Terbukti Secara Kode (`kit/check.py`)** | Mendukung `MCPClient` di atas `session.http`, menjaga $< 8$ request paralel, dan mengembalikan `session.final_message` dalam $< 1$ detik saat sinyal `cancel` diterima. | 
| **Kalibrasi Margin Adaptif (**$\delta_k^*$**) & Sensitivitas Diskret (**$\widehat{\lambda}_k$**)** | **Hipotesis Teoretis (Wajib Ablasi)** | Jalankan ablasi pada 15 tugas `checks`/`checks-judge` di `eval/dev_set.yaml`: ukur kenaikan rasio kelolosan gerbang $G=1$ dan perubahan skor objektif $O'$ dibandingkan tanpa margin ($\delta = 0$). | 
| **Kebijakan Penghentian *Bellman VoI* (**$\max_a \mathrm{VoI}(a) \le 1$**)** | **Hipotesis Teoretis (Wajib Ablasi)** | Plot kurva *Dev Score vs. Average Cost (\$)* untuk jumlah putaran maksimum $R \in \{1, 2, 3, 4\}$ guna membuktikan posisi sistem di atas *Performance-Cost Pareto Frontier*. | 

## 9. MODUL KERNEL VERIFIKASI MANDIRI (`edt_kernels.py` — PUTARAN 2 GPT-6 ASTRA)

Untuk memastikan fase `independent_audit` tidak sekadar menjalankan skrip ad-hoc yang rapuh atau menghasilkan *false assurance*, file `serve.py` secara otomatis menyebarkan modul mandiri **`edt_kernels.py`** (Python 3.12 *standard library only*, 2.558 baris) ke `/tmp/edt_kernels.py` di dalam *task container*.

### 9.1 Tiga Batas Sertifikasi Eksplisit (Anti-*False Assurance*)

1. **Ketidakpastian Optimizer (`DiscreteRiskBudgetOptimizer`)**: Empat komponen ketidakpastian $m_k = u_{k,\mathrm{num}} + u_{k,\mathrm{model}} + u_{k,\mathrm{extract}} + u_{k,\mathrm{quant}}$ diperlakukan sebagai **batas galat aditif deterministik** (*additive error bounds*), bukan otomatis diasumsikan sebagai simpangan baku Gaussian. Probabilitas kelolosan $p(x)$ dan gerbang $G(x)$ dipasok secara eksplisit oleh pemanggil:
   

   $$
   \mathcal{F}(\delta) = \{x \in \mathcal{X}_{\mathrm{cand}} : h_k(x) + \delta_k \le B_k,\; \forall k\}, \qquad \delta_k \in \{a\,m_k : a \in A_k,\; a \ge 1\}
   $$

   
   Sensitivitas biaya beda-hingga diskret dihitung tanpa mengarang nilai ketika himpunan yang diperketat kosong ($\mathcal{F}(\delta + \Delta_k e_k) = \varnothing \implies \text{status } \mathtt{infeasible\_step}$):
   

   $$
   \widehat{\lambda}_k(\delta) = \frac{\min_{x \in \mathcal{F}(\delta + \Delta_k e_k)} c(x) - \min_{x \in \mathcal{F}(\delta)} c(x)}{\Delta_k}
   $$

   
   Untuk setiap konfigurasi buffer $\delta$, kandidat dikelompokkan ke dalam tiga peran portofolio (`safe_anchor`, `pareto_optimal`, dan `tight_boundary`) dengan pencatatan tumpang-tindih peran (`role_overlap`).

2. **Geometri 3D & Clearance (`SpatialClashAndClearanceVerifier`)**: Jarak *segment–OBB* dan *capsule–OBB* dihitung secara analitik eksak, sedangkan silinder berujung datar (*flat-ended cylinder*) dan pasangan benda konveks lainnya menggunakan *support-mapping narrow phase* (algoritma Frank-Wolfe / Gilbert-Johnson-Keerthi dengan saksi dual) pada selisih Minkowski $C = A - B$. Untuk $v \in C$ dan $w = \arg\min_{z \in C} v^\top z$, jarak sejati $d(A, B)$ dijamin berada di dalam interval:
   

   $$
   \max\!\left(0, \frac{v^\top w}{\|v\|}\right) \le d(A, B) \le \|v\|
   $$

   
   Apabila batas bawah dan batas atas mengapit ambang batas clearance ($d_{\mathrm{lower}} < c_{\mathrm{req}} + \epsilon_{\mathrm{geom}} \le d_{\mathrm{upper}}$), sertifikat wajib mengembalikan status **`indeterminate`** (bukan `pass`).

3. **Konvergensi CFD/LES (`CFDMeshConvergenceCertifier`) & Audit Drift Spreadsheet (`SpreadsheetLineageAndDriftAuditor`)**:

   * **CFD/LES**: Menghitung orde konvergensi teramati $p$ melalui iterasi titik-tetap teredam (*damped fixed-point*) dengan *fallback* biseksi log-grid untuk rasio penghalusan tak-seragam ($r_{21} \ne r_{32}$), indeks *Grid Convergence Index* ($\mathrm{GCI}_{21}, \mathrm{GCI}_{32}$), ketidakseimbangan kekekalan massa/energi, serta uji stasioneritas deret waktu LES berbasis *batch means* dan waktu autokorelasi terintegrasi.

   * **Spreadsheet (`.xlsx`)**: Membedah arsip ZIP/XML OpenXML secara langsung (`xl/workbook.xml`, `xl/sharedStrings.xml`, `xl/worksheets/sheet*.xml`), mendeteksi *hidden sheets/rows/columns*, *named ranges* yang rusak (`#REF!`), siklus dependensi (algoritma Tarjan SCC), dan menghitung ulang rumus rekursif (`SUM`, `AVERAGE`, `MIN`, `MAX`, `IF`, `ABS`, `ROUND`, `SQRT`, `LN`, `LOG`, `LOG10`, `EXP`, `SIN`, `COS`, `TAN`, `PI`) untuk membandingkan `<f>` terhadap nilai cache `<v>`. Sel dengan formula eksternal/volatil/tak-didukung diberi label **`unverified`** (membaca `<v>` saja tidak pernah dianggap membuktikan *freshness*).

## 10. ARSITEKTUR HIBRIDA Aurexis Harness & AUDIT PRESISI KODE CLAUDE OPUS 5.5

Hasil *red-teaming* oleh **Claude Opus 5.5** terhadap rancangan **GPT-6 Astra** berhasil menutup empat celah sistem praktis yang sering menggagalkan agen pada eksekusi 60–120 menit di dalam kontainer nyata:

### 10.1 Empat Peningkatan Utama Arsitektur Aurexis Harness

1. **Protokol Aksi Berbatas Tag Hibrida (*Hybrid Delimited Action Protocol*)**:

   * Menghilangkan keharusan menulis skrip Python 300+ baris di dalam string JSON (`"command": "python3 -c "...""`) yang rentan terkena kegagalan *escaping* 4 lapis (JSON \$	o$ Shell $	o$ Python $	o$ Regex/XML).

   * Model cukup mengeluarkan amplop kendali JSON ringkas (`phase_summary`, `ready_to_commit`, `final_message`, `deliverable_paths`, `state_patch`), lalu meletakkan kode mentah tanpa *escaping* di dalam blok `<file_write path="/app/solver.py">...</file_write>` dan `<exec_script timeout="300">...</exec_script>`. Parser `parse_hybrid_response()` di `serve.py` tetap 100% kompatibel mundur (*backward-compatible*) dengan respons JSON murni.

2. **Optimasi Alokasi Risiko Waktu-Polinomial** $O(N \cdot M_H)$ **untuk** $M_H \ge 11$ **(`DiscreteRiskBudgetOptimizer`)**:

   * Pada tugas *co-authored* PLE yang rata-rata memiliki $29,9$ *constraints* ($3^{30} pprox 2,06 	imes 10^{14} > 100.000$), enumerasi Kartesian penuh milik Astra sebelumnya langsung gagal dengan `ValueError("buffer configuration limit exceeded")`.

   * Di `edt_kernels.py` v3, ketika $\prod_{k=1}^{M_H} |A_k| \le 	ext{max\_configurations}$, optimizer menjalankan enumerasi Kartesian eksak (`enumerated_discrete_buffer_domain`); ketika $\prod_{k=1}^{M_H} |A_k| > 	ext{max\_configurations}$, optimizer otomatis beralih ke **ekspansi *Lagrangian Sensitivity-Guided Greedy & Frontier*** (`lagrangian_greedy_frontier_domain`) berorde $O(	ext{max\_configurations} \cdot M_H)$ tanpa melempar error.

3. **25 Fungsi Rekayasa/Keuangan Excel & Jembatan Geometri Mentah STEP/IFC + DXF (`edt_kernels.py`)**:

   * `SpreadsheetLineageAndDriftAuditor` kini mengevaluasi secara penuh 25 fungsi Excel (`SUM`, `AVERAGE`, `MIN`, `MAX`, `COUNT`, `ABS`, `SQRT`, `IF`, `IFERROR`, `ROUND`, `LN`, `LOG`, `LOG10`, `EXP`, `SIN`, `COS`, `TAN`, `PI`, `ATAN2`, `DEGREES`, `RADIANS`, `INDEX`, `MATCH`, `VLOOKUP`, `XLOOKUP`, `SUMIF`, `SUMIFS`, `COUNTIF`, `COUNTIFS`, `NPV`, `IRR`, serta operator penggabungan teks `&`), ditambah kelas mandiri `SpreadsheetFormulaEvaluator`.

   * Fungsi `extract_ifc_primitives(ifc_path)` dan `extract_dxf_primitives(dxf_path)` mem-parsing rantai matriks transformasi homogen $4	imes 4$ `IFCLOCALPLACEMENT` \$	o$ `IFCAXIS2PLACEMENT3D` secara rekursif, mendeteksi satuan panjang otomatis (`IFCSIUNIT` `.MILLI.`/`.CENTI.`/`.METRE.`), dan mengonversi `IFCEXTRUDEDAREASOLID` (`IFCRECTANGLEPROFILEDEF`, `IFCCIRCLEPROFILEDEF`) maupun entitas DXF ASCII (`LINE`, `LWPOLYLINE`, `CIRCLE`) langsung menjadi primitif `SpatialClashAndClearanceVerifier`.

4. **Buku Besar Status Persisten (`PersistentStateLedger` di `/tmp/edt_state.json`), Prefix 3-Breakpoint, & Sinyal Waktu Anthropic (`elapsed Xs / Ys`)**:

   * Menyimpan fakta terverifikasi, status *constraint*, daftar periksa (*checklist*), dan riwayat aksi/galat lintas putaran tanpa memutasi *cached prefix*.

   * Mengadopsi panduan resmi [Prompting Claude Opus 5.5](https://platform.claude.com/docs/en/build-with-claude/prompt-engineering/prompting-claude-opus-5-5) dengan menyuntikkan `UNATTENDED_AGENT_SYSTEM_PROMPT`, klasifikasi regim otomatis (`classify_task_regime`: `judge` vs `checks-judge` beserta fokus disiplin *Mechanical*, *Electrical*, *Civil*, *Structural*), dan sinyal waktu `elapsed Xs / Ys` di setiap fase.

### 10.2 Empat Bug pada Draf Kode Mentah Opus 5.5 yang Telah Diperbaiki di Produksi

| No | Bug pada Draf Kode Mentah Opus 5.5 | Penyebab & Dampak jika Tidak Diperbaiki | Solusi di `serve.py` & `edt_kernels.py` v3 Kita | 
| ----- | ----- | ----- | ----- | 
| **1** | `_parse_tag_attributes` menggunakan `shlex.split(raw_attributes)` lalu memeriksa `if len(tokens) % 2: raise HybridProtocolError` | `shlex.split('path="/app/solver.py"')` menghasilkan 1 token (`['path=/app/solver.py']`, ganjil!), sehingga setiap tag `<file_write path="...">` atau `<exec_script timeout="300">` langsung gagal dengan `HybridProtocolError`! | Diganti dengan parser atribut berbasis *regular expression* (`ATTR_RE`) yang memisahkan pasangan `key="value"`, `key='value'`, atau `key=value` secara eksak. | 
| **2** | `_ifc_placement_matrix` menukar urutan argumen `IFCLOCALPLACEMENT` (`args[0]` vs `args[1]`) dan melakukan dereferensi ganda `entities[relative][1][0]` | Dalam standar ISO 10303-21 STEP/IFC, `IFCLOCALPLACEMENT(PlacementRelTo, RelativePlacement)` menempatkan *parent* di `args[0]` dan `IFCAXIS2PLACEMENT3D` di `args[1]`. Dereferensi ganda justru menunjuk ke `IFCCARTESIANPOINT` sehingga matriks rotasi/translasi kembali menjadi matriks identitas (`_mat_identity()`). | Memperbaiki urutan sesuai standar ISO 10303-21 (`parent_id = args[0]`, `rel_id = args[1]`), menambahkan proteksi siklus penempatan, serta deteksi satuan otomatis dari `IFCSIUNIT`. | 
| **3** | `extract_ifc_primitives` menghasilkan silinder dengan atribut `center` + `axis` + `half_length` tanpa `id` dan tanpa titik ujung `a`, `b` | `SpatialClashAndClearanceVerifier.prepare()` milik Astra mewajibkan atribut `id` unik serta titik ujung `a` dan `b` untuk primitif silinder/kapsul/segmen. | `extract_ifc_primitives` kini menyertakan `id` unik (`{prod_type}_{prod_id}_{solid_id}`) sekaligus titik ujung `a`, `b` dan `center`, `axis`, `half_length`; `prepare()` juga diperluas agar menerima kedua format tersebut. | 
| **4** | `extract_dxf_primitives` memeriksa `if code == 0: if value == "ENTITIES": in_entities = True` | Dalam spesifikasi AutoCAD DXF, header seksi ditulis sebagai pasangan `(0, "SECTION")` diikuti **`(2, "ENTITIES")`** (group code `2`, bukan `0`!). Akibatnya `in_entities` selalu `False` dan parser mengembalikan list kosong `[]`. | Diperbaiki dengan memeriksa `if code == 2 and uval == "ENTITIES": in_entities = True` sehingga seluruh entitas `LINE`, `LWPOLYLINE`, dan `CIRCLE` berhasil diekstrak secara akurat. | 
