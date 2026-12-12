# Talep koduyla müşteri iletişimi

Müşteri hizmet ve soru türünü seçer, rastgele oluşturulmuş 256 bit talep kodunu
saklar, aynı sitede kodla yanıtını sorgular. Ham kod veritabanına yazılmaz;
SHA-256 özeti tutulur. Ad, telefon, e-posta, serbest metin ve IP uygulama
tablosunda tutulmaz. Barındırma logları ayrı değerlendirilmelidir.
Yanıt sorgulama süresi 30 gündür; bu süre fiziksel imha garantisi değildir.
Kayıt saklama ve log politikası ayrıca değerlendirilmelidir.

Yetkili işletme sahibi Neon konsolunda (veya yetkilendirilmiş yönetim aracında)
inbound_interest.conversations tablosundaki bekleyen talepleri inceler.
Önce SELECT ticket_hash, service, question, reply, created_day FROM
inbound_interest.conversations WHERE reply='pending' ORDER BY created_day;
Ardından belirli talep için parametreli UPDATE ile yalnız reply alanını değiştirir.
İzinli durumlar: pending, reviewing, available, unavailable, details_needed.
Gerçek talebi incelemeden olumlu yanıt veya fiyat taahhüdü verilmez.
Public app role can only open and look up a specific code through restricted
functions; it cannot list conversations or change owner replies.
No automatic advertising, email, CRM eligibility changes or personal data publication.
The channel is a structured request and response portal, not a free-text chat.
