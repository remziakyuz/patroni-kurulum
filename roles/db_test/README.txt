=====================================================================
  pgbench - HAProxy / Patroni PostgreSQL DB Test Kılavuzu
  patroni-kvm/roles/db_test
=====================================================================

GENEL BAKIŞ
-----------
Bu rol, HAProxy üzerinden Patroni HA kümesindeki PostgreSQL'i test eder.
pgbench aracıyla yazma (master) ve okuma (replica) yük testi yapar;
replikasyon durumunu, tablo istatistiklerini ve cache hit oranını ölçer.
Tüm sonuçlar HTML raporuna aktarılır (reports/ dizini).

Test akışı:
  Yazma: patroni01 (runner), HAProxy VIP:5432 üzerinden Patroni master'a bağlanır.
  Okuma: patroni01 (runner), HAProxy VIP:5433 üzerinden Patroni replica'ya bağlanır.

HAProxy'nin sağlık kontrolü Patroni REST API'sine (port 8008) bağlıdır:
  /master  yalnızca primary'e yönlendirir (write port)
  /replica yalnızca replica'ya yönlendirir (read port)


ÖN KOŞULLAR
-----------
1. Tüm Patroni düğümleri çalışıyor olmalı:
     patronictl -c /etc/patroni/patroni.yml list

2. HAProxy ve Keepalived çalışıyor olmalı (iki HAProxy sunucusunda):
     systemctl status haproxy keepalived

3. Keepalived VIP (10.10.0.43) aktif HAProxy üzerinde tanımlı olmalı:
     ip addr show | grep 10.10.0.43

4. patroni01'den VIP'ye bağlantı açık olmalı:
     psql -h 10.10.0.43 -p 5432 -U postgres -c "SELECT 1"

5. Vault şifresi hazır olmalı (super_password vault'tan gelir):
     cat .vault_pass   # veya --ask-vault-pass kullan


TEMEL ÇALIŞTIRMA
----------------

# Vault şifresi dosyayla:
ansible-playbook -i inventory/infra.yml 05-db-test.yml \
  --vault-password-file .vault_pass

# Vault şifresi elle girerek:
ansible-playbook -i inventory/infra.yml 05-db-test.yml \
  --ask-vault-pass

# Dry-run (bağlantı ve syntax kontrolü; DB oluşturulmaz):
ansible-playbook -i inventory/infra.yml 05-db-test.yml \
  --vault-password-file .vault_pass --check


PARAMETRE OVERRIDE'LARI
-----------------------
Tüm parametreler -e ile komut satırından geçirilebilir:

  -e db_test_scale=50         # Veri boyutu yaklaşık scale x 16 MB olur (50 için ~800MB)
  -e db_test_scale=200        # Varsayılan (~3.2 GB)
  -e db_test_scale=500        # Ağır yük (~8 GB)

  -e db_test_clients=10       # Eş zamanlı bağlantı sayısı (varsayılan: 10)
  -e db_test_threads=4        # Worker thread (varsayılan: 2)
  -e db_test_duration=120     # Test süresi saniye (varsayılan: 60)

  -e db_test_cleanup=true     # Test sonrası pgbench_test DB'yi sil
  -e db_test_db_name=mytest   # Farklı bir DB adı kullan

Örnek - hızlı kontrol testi (küçük veri, kısa süre):
  ansible-playbook -i inventory/infra.yml 05-db-test.yml \
    --vault-password-file .vault_pass \
    -e db_test_scale=10 -e db_test_duration=30

Örnek - ağır yük testi:
  ansible-playbook -i inventory/infra.yml 05-db-test.yml \
    --vault-password-file .vault_pass \
    -e db_test_scale=500 -e db_test_clients=50 \
    -e db_test_threads=8 -e db_test_duration=300


TEST AŞAMALARI
--------------

AŞAMA 1 - Veritabanı Hazırlama
  - Önceki pgbench_test DB silinir (varsa)
  - Yeni pgbench_test DB oluşturulur (write port, master'a gider)
  - pgbench --initialize ile tablolar ve veriler yüklenir
    (pgbench_accounts, pgbench_branches, pgbench_tellers, pgbench_history)

AŞAMA 2 - Replikasyon Bekleme
  - pg_stat_replication'da streaming replica sayısı > 0 olana kadar beklenir
  - Maksimum 60 saniye; her saniye kontrol eder
  - Zaman aşımı olursa test durur (replica yok anlamına gelir)

AŞAMA 3 - Yazma Testi (TPC-B)
  - pgbench standart TPC-B senaryosu (INSERT + UPDATE)
  - Hedef: HAProxy VIP:5432 (write port, master'a gider)
  - Ölçülen: TPS (transactions per second), ortalama gecikme (ms)

AŞAMA 4 - Okuma Testi (SELECT only)
  - pgbench -S (SELECT only) senaryosu
  - Hedef: HAProxy VIP:5433 (read port, replica'ya gider)
  - Ölçülen: TPS, ortalama gecikme (ms)

AŞAMA 5 - İstatistik Toplama
  - DB boyutu (pg_database_size)
  - Replikasyon durumu (pg_stat_replication: write_lag, replay_lag, sync_state)
  - Cache hit oranı (pg_stat_database)
  - Tablo istatistikleri (seq_scan, idx_scan, INSERT/UPDATE/DELETE sayıları)
  - PostgreSQL sürümü

AŞAMA 6 - HTML Rapor
  - /tmp/db-test-report.html olarak patroni01'de oluşturulur
  - Controller'a çekilir: reports/db-test-YYYY-MM-DD-HHMM.html
  - Her çalıştırma ayrı dosya oluşturur (üzerine yazmaz)


RAPORU AÇMA
-----------
Test bittikten sonra raporu tarayıcıda açın:

  firefox reports/db-test-$(date +%Y-%m-%d)*.html
  # veya
  ls -lt reports/db-test-*.html | head -1

Rapor içeriği:
  - Özet kartlar: DB boyutu / Yazma TPS / Okuma TPS / Cache Hit %
  - Test parametreleri tablosu
  - Yazma ve okuma pgbench çıktısı (ham + özet)
  - Tablo istatistikleri
  - Replikasyon durumu (write_lag, replay_lag, sync_state)
  - HAProxy bağlantı özeti


DİKKAT EDİLECEKLER
-------------------

1. SCALE BOYUTU
   scale=200 için pgbench_accounts tablosu 20 milyon satır, toplam ~3.2 GB.
   Init süresi: 200 scale için ~3-5 dakika sürebilir.
   Patroni düğümlerinde yeterli disk alanı olduğundan emin olun:
     df -h /var/lib/pgsql

2. BAĞLANTI SINIRLARI
   max_connections (PostgreSQL varsayılan: 100).
   db_test_clients değeri max_connections'ı aşarsa bağlantı hatası alınır.
   Küme genelindeki mevcut bağlantıları kontrol edin:
     psql -h 10.10.0.43 -p 5432 -U postgres \
       -c "SELECT count(*) FROM pg_stat_activity"

3. REPLIKASYON GECİKMESİ
   Yazma testi sırasında replica'da veri geride kalabilir.
   Test bitince replay_lag değerini rapordan inceleyin.
   Yüksek lag (> 1s) disk I/O veya ağ sorununa işaret eder.

4. VIP BAĞLANTISI
   Test runner (patroni01) ile HAProxy VIP arasında firewall kuralı olabilir.
   Test öncesi manuel kontrol:
     psql -h 10.10.0.43 -p 5432 -U postgres -c "SELECT pg_is_in_recovery()"
     # false çıkarsa master'a bağlanılmıştır
     psql -h 10.10.0.43 -p 5433 -U postgres -c "SELECT pg_is_in_recovery()"
     # true çıkarsa replica'ya bağlanılmıştır


5. VAULT
   super_password vault.yml'den gelir. Vault dosyası olmadan playbook hata verir.
   Vault şifresini .vault_pass dosyasına koyarsanız:
     echo "şifreniz" > .vault_pass && chmod 600 .vault_pass
   Git'e commit etmeyin (.gitignore'a ekleyin):
     echo ".vault_pass" >> .gitignore


PGBOUNCER ÜZERİNDEN TEST
-------------------------
HAProxy'nin yanı sıra PgBouncer portları da test edilebilir.
PgBouncer write/read portları sırasıyla 6432 ve 6433'tür.

  ansible-playbook -i inventory/infra.yml 05-db-test.yml \
    --vault-password-file .vault_pass \
    -e db_test_write_port=6432 \
    -e db_test_read_port=6433

  NOT: PgBouncer transaction pooling modundayken pgbench'in prepared statement
  kullandığı durumlarda hata alınabilir. Bu durumda pgbench'e
  --protocol=simple eklenebilir (tasks/main.yml'i düzenleyin).


FAILOVER TESTİ
--------------
HAProxy yük dengesi altında Patroni failover'ını test etmek için:

1. Test başlatın (uzun süreli):
     ansible-playbook -i inventory/infra.yml 05-db-test.yml \
       --vault-password-file .vault_pass \
       -e db_test_duration=300 -e db_test_clients=20

2. Başka bir terminalde, test çalışırken mevcut primary'i durdur:
     # Primary'nin hangi düğüm olduğunu öğren:
     patronictl -c /etc/patroni/patroni.yml list

     # O düğümde Patroni'yi durdur:
     ssh root@10.10.0.44 "systemctl stop patroni"

3. Gözlemle:
   - pgbench çıktısında kısa bir gecikme (birkaç saniye) olmalı
   - HAProxy otomatik olarak yeni primary'e yönlenmeli
   - Patronictl listesinde yeni lider seçilmeli

4. Bırakılan düğümü geri getir:
     ssh root@10.10.0.44 "systemctl start patroni"

   Failover sırasında pgbench'in kesintisiz çalışmaya devam etmesi
   HAProxy health check + Patroni'nin düzgün çalıştığını kanıtlar.


SORUN GİDERME
-------------

SORUN: "FATAL: role 'postgres' does not exist"
ÇÖZÜM: PostgreSQL'de postgres kullanıcısı oluşturulmamış.
  ssh root@10.10.0.44 "su - postgres -c 'psql -c \"\\du\"'"

SORUN: "could not connect to server: Connection refused" (port 5432)
ÇÖZÜM: HAProxy çalışmıyor ya da VIP aktif değil.
  ssh root@10.10.0.41 "systemctl status haproxy keepalived"
  ip addr show | grep 10.10.0.43

SORUN: "could not connect to server: Connection refused" (port 5433)
ÇÖZÜM: Tüm replica'lar down veya HAProxy read backend'i devre dışı.
  curl -s http://10.10.0.44:8008/replica | python3 -m json.tool
  curl -s http://10.10.0.45:8008/replica | python3 -m json.tool

SORUN: Replikasyon bekleme zaman aşımı (60 saniye geçti)
ÇÖZÜM: pg_stat_replication boş - replica yok veya streaming değil.
  psql -h 10.10.0.43 -p 5432 -U postgres \
    -c "SELECT * FROM pg_stat_replication"

SORUN: "PGPASSWORD" ile bağlanılamıyor, parola hatası
ÇÖZÜM: vault_super_password yanlış veya vault açılmamış.
  ansible-vault view group_vars/all/vault.yml --vault-password-file .vault_pass

SORUN: Rapor oluşmuyor (fetch başarısız)
ÇÖZÜM: /tmp üzerinde yazma izni eksik. patroni01'de kontrol:
  ssh root@10.10.0.44 "ls -la /tmp/db-test-report.html"

SORUN: Cache hit oranı çok düşük (< 80%)
AÇIKLAMA: pgbench init sonrası ilk test döngüsünde disk'ten okuma yapılır.
  shared_buffers yetersiz olabilir (varsayılan 128MB PostgreSQL'de).
  İkinci testte oran yükselir. Sürekli düşükse:
    SHOW shared_buffers;  -- bağlanıp kontrol edin


RAPORLAR DİZİNİ
---------------
reports/ dizinindeki her HTML dosyası tarih+saat damgalıdır.
Karşılaştırma için birden fazla test sonucunu yan yana açabilirsiniz.

Eski raporları temizlemek için:
  find reports/ -name "db-test-*.html" -mtime +30 -delete


ÖZET - HIZLI BAŞVURU
--------------------
Ön kontrol:
  patronictl -c /etc/patroni/patroni.yml list
  systemctl status haproxy keepalived   # HAProxy sunucularında
  ip addr show | grep 10.10.0.43      # VIP aktif mi?

Standart test:
  ansible-playbook -i inventory/infra.yml 05-db-test.yml \
    --vault-password-file .vault_pass

Hızlı smoke test:
  ansible-playbook -i inventory/infra.yml 05-db-test.yml \
    --vault-password-file .vault_pass \
    -e db_test_scale=10 -e db_test_duration=30

PgBouncer testi:
  ansible-playbook -i inventory/infra.yml 05-db-test.yml \
    --vault-password-file .vault_pass \
    -e db_test_write_port=6432 -e db_test_read_port=6433

Temizlik (test DB sil):
  ansible-playbook -i inventory/infra.yml 05-db-test.yml \
    --vault-password-file .vault_pass \
    -e db_test_cleanup=true -e db_test_scale=1 -e db_test_duration=1
