# Выборочная маршрутизация через AmneziaWG на OpenWrt

[setup.yml](setup.yml) запускается с компьютера по SSH. Он принимает существующее
подключение `awg0` или клиентский профиль AmneziaWG. Список сайтов на роутере
обновляется независимо от компьютера.

## Быстрый старт

1. Установите на роутере подходящие для его ядра пакеты AmneziaWG. Нужны
   `awg`, драйвер netifd `amneziawg`, OpenWrt с UCI, fw4/nftables, сетями
   `lan` и `wan`, одной службой dnsmasq и SSH-доступом администратора.
   Отключите flow offloading в настройках firewall. Ускоренные потоки могут
   обходить проверку пакетов. Плейбук проверит эту настройку до установки.
2. Проверьте адрес роутера и отпечаток ключа SSH при первом подключении.
   Запускайте настройку из LAN. Сохраните резервную копию настроек устройства
   перед первой установкой. Закройте несохранённые изменения LuCI.
3. Установите Ansible на компьютере. Проверено с Python 3.12 и ansible-core
   2.20.12 на ASUS TUF-AX4200 с OpenWrt 23.05.5. На роутере Python не нужен.

```bash
git clone https://github.com/magistrser/domain-routing-openwrt.git
cd domain-routing-openwrt
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install 'ansible-core>=2.19,<2.21'
```

Замените адрес в примерах адресом своего роутера. Запятая после адреса нужна
Ansible для инвентаря из одного устройства. С SSH-ключом уберите `--ask-pass`.

**Если уже работает awg0**, проверьте план и примените его.

```bash
ansible-playbook setup.yml -i '192.168.1.1,' -u root --ask-pass --check
ansible-playbook setup.yml -i '192.168.1.1,' -u root --ask-pass
```

**Для нового клиента** передайте путь к файлу на компьютере. Сначала добавьте
`--check`, чтобы проверить профиль и совместимость без применения.

```bash
ansible-playbook setup.yml -i '192.168.1.1,' -u root --ask-pass \
  -e awg_mode=config -e "awg_config_file=$HOME/vpn/client.conf"
```

Для каждого роутера используйте отдельный профиль. Режим `config` меняет
клиента `awg0` на устройстве. Сервер VPN не изменяется. Файл остаётся на
компьютере. Параметры передаются через stdin SSH, клиентские ключи на самом
роутере сохраняются в штатной конфигурации UCI. Храните профиль вне Git.

Поддерживается профиль с одной секцией `[Interface]` и одной `[Peer]`,
IPv4-адресом с маской, параметрами Jc, Jmin, Jmax, S1, S2 и числовыми H1–H4,
ключами клиента и сервера, Endpoint в виде DNS-имени или IPv4 с портом,
AllowedIPs с `0.0.0.0/0`. Допускаются MTU, ListenPort, PresharedKey,
PersistentKeepalive (по умолчанию 25 секунд). Дополнительные поля новых версий
AWG и команды PostUp/PostDown не принимаются. IPv6-маршруты из файла
не устанавливаются. Поле DNS профиля не меняет выбранный резолвер Stubby.

## Управление доменами

В режиме AWG плейбук использует [основной список](https://github.com/itdoginfo/allow-domains)
и [дополнительный domains.txt](https://github.com/magistrser/vpn-router/blob/main/domains.txt).
Второй файл публичный. Вносите только имена и подсети, которыми готовы поделиться.
По одной записи на строку, без протокола, звёздочек и пути. Поддомены
учитываются автоматически. Для IDN используйте Punycode.

```text
# Комментарий
example.org
video.example.net
# Один из диапазонов Telegram
149.154.160.0/20
```

Для прямых подключений без DNS указывайте IPv4-подсети в CIDR от /8 до /32.
Используйте адрес начала сети. Диапазоны, пересекающие частные адреса,
CGNAT, link-local и loopback, отклоняются.

По умолчанию роутер скачивает [подсети Telegram](https://core.telegram.org/resources/cidr.txt)
через `awg0`. Укажите дополнительные HTTPS-источники в `additional_subnet_lists`.
Для Telegram требуется минимум 9 разных IPv4-подсетей. Для других файлов
по умолчанию достаточно одной при первой загрузке. Строки с IPv6
пропускаются. Домены оставляйте в `domains.txt`. Дублировать там
подсети Telegram не нужно, иначе удалённые из источника диапазоны останутся
направленными через VPN. При первом запуске нужен работающий туннель.

Подсети хранятся отдельно в наборе `vpn_extra4`. Служба обновляет его
одной транзакцией nftables, сохраняя адреса, добавленные через DNS.
При перезапуске firewall восстанавливает подсети из `/etc/getdomains/ipv4.lst`.
Уже установленные соединения могут сохранять прежний маршрут до переподключения.

Сохраните изменения в ветке `main`. Роутер проверяет списки при старте
и каждые 8 часов. Для немедленного обновления запустите на роутере
`/etc/init.d/getdomains start`. Если GitHub ещё отдаёт прошлую версию
файла, повторите обновление через пять минут. Повторный запуск Ansible с теми же
настройками также проверяет источники.

Для своего списка замените источники через `-e @settings.yml`.
`additional_domain_lists: []` отключает дополнительные файлы доменов.
`additional_subnet_lists: []` отдельно отключает загрузку файлов подсетей.
В примере приведены настройки по умолчанию для `setup.yml`.

```yaml
country: russia-inside
additional_domain_lists:
  - https://raw.githubusercontent.com/magistrser/vpn-router/main/domains.txt
additional_subnet_lists:
  - https://core.telegram.org/resources/cidr.txt
additional_domains: []
domains_update_cron: "0 */8 * * *"
primary_min_domains: 900
subnet_min_entries:
  https://core.telegram.org/resources/cidr.txt: 9
dns_exempt_ipv4: []
block_dns_853: false
```

Допустимые значения `country` — `russia-inside`, `russia-outside`, `ukraine`.
Указывайте прямые публичные HTTPS-адреса без токенов. Удалите все активные
строки, оставив комментарий, чтобы отключить правила из файла. Пустой ответ
сервера считается ошибкой. Для каждого URL хранится последняя корректная копия
в `/etc/getdomains`. При первом сбое без сохранённой копии активный список
остаётся прежним. Изменения проходят проверку dnsmasq перед применением.

Для `russia-inside` требуется от 900 уникальных доменных правил, для других
регионов при первой загрузке достаточно одного. Основной список и каждый
источник подсетей также должны сохранить не менее 80% числа уникальных
записей предыдущей принятой версии. При резком сокращении проверьте
`logread -e getdomains` и сам источник. Порог объёма не обнаруживает
подмену записей при сохранении размера. Ручной `domains.txt` можно
сокращать без этих ограничений. В `subnet_min_entries` указывайте только
адреса из `additional_subnet_lists`.

Каждые пять минут cron запускает `/etc/init.d/getdomains repair` отдельно
от проверки туннеля. Роутер проверяет контрольную сумму кэша и сверяет
покрытие IPv4 в `vpn_extra4` с сохранёнными подсетями. Смежные диапазоны
nftables может объединить. При расхождении роутер восстанавливает элементы
`vpn_extra4` одной транзакцией без скачивания файлов и перезапуска сети.
При повреждении кэша он оставляет активный набор без изменений. Для
обновления кэша запустите `/etc/init.d/getdomains start`. Отсутствие
самой таблицы или набора требует проверки firewall.

## Защита трафика и DNS

Роутер перехватывает обычные DNS-запросы из LAN на TCP и UDP порт 53,
даже если клиент явно указал внешний DNS. Запросы обрабатывает dnsmasq.
Stubby перебирает существующие серверы по порядку. В конец списка
добавляется [Quad9 без фильтрации](https://docs.quad9.net/services/)
с проверкой имени `dns10.quad9.net` в TLS. Нужна конфигурация Stubby
через UCI с включённым DNS-over-TLS.

Внешний DNS на порту 853 разрешён. Для блокировки DoT и DoQ на этом
порту задайте `block_dns_853: true` в YAML. При строгом Private DNS
это может отключить DNS на клиенте. Настройка не блокирует запросы
самого роутера. Для исключений используйте, например,
`dns_exempt_ipv4: ["192.168.1.50"]`. Исключения по IPv4 действуют только
на правила DNS. DoH на порту 443, собственный VPN и кэш клиента могут
помешать роутеру узнать адрес сайта.

При запуске обновлятора и каждые 20 минут роутер запрашивает у локального
dnsmasq IPv4-адреса популярных сайтов. Прогрев обрабатывает только имена,
которые уже входят в активные доменные правила, включая поддомены.
По умолчанию кандидаты на прогрев — ChatGPT, OpenAI, Claude, YouTube,
Telegram, Discord, LinkedIn и Obsidian. Задайте свой список точных имён
в `dns_warm_hosts`, например `["www.youtube.com", "web.telegram.org"]`.
Пустой список отключает прогрев. Ошибка запроса не удаляет известные
адреса. При следующем прогреве роутер повторит попытку.

IPv4 из ответов для выбранных доменов попадают в набор `vpn_domains`.
Firewall маркирует пакеты из LAN
меткой `0x1`, правило с приоритетом 100 выбирает таблицу `99 vpn` и `awg0`.
Kill Switch работает в цепочке `awg_guard` nftables. Он отбрасывает
пакеты из LAN к адресам из `vpn_domains` и
`vpn_extra4`, а также IPv4 с меткой `0x1`, если они выходят через другой
интерфейс. Проверка выполняется и для установленных соединений. Защита
зависит от работающего firewall и содержимого наборов. При потере цепочки
блокировки и маршрута VPN возможен выход через WAN. Защита не охватывает
IPv6, запросы самого роутера и пока неизвестные ему IP.
Остальной трафик использует основной маршрут. Домены на общем IP могут
маршрутизироваться вместе. После удаления имени из списка уже добавленный IP
может остаться в наборе до пересоздания firewall. Обновление списков не
очищает рабочий набор.

При обновлении старой установки плейбук проверяет прежние скрипты
и снимает резервный маршрут `prohibit default metric 100` только после
проверки firewall, DNS и туннеля. При откате возвращает его.

## Проверка и восстановление

Раз в минуту cron запускает `/usr/sbin/awg-watchdog`. Он проверяет правила
маркировки и защиты, маршрут, доступность интернета через туннель и возраст
последнего рукопожатия (менее 240 секунд). После трёх подряд сбоев туннеля
перезапускается только `awg0`, не чаще раза в 10 минут. Если отсутствует
основной маршрут или нарушены правила firewall, watchdog пишет в журнал
и пропускает перезапуск. Восстановите основное соединение или проверьте
правила и повторите настройку. Ключ `--check` дополнительно сверяет
подсети с кэшем без перезапуска, исправлений и изменения счётчиков.

На роутере можно проверить состояние без вывода ключей.

```sh
ip -4 rule show
ip -4 route show table vpn
nft list chain inet fw4 mangle_prerouting
nft list chain inet fw4 awg_guard
nft list chain inet fw4 awg_dns
nft list set inet fw4 vpn_extra4
/etc/init.d/getdomains check
/usr/sbin/awg-watchdog --check
logread -e awg-watchdog
dnsmasq --test --conf-file=/tmp/dnsmasq.d/domains.lst
logread -e getdomains
```

Для немедленного восстановления подсетей из кэша используйте
`/etc/init.d/getdomains repair`. Для внеочередного DNS-прогрева
запустите `/etc/init.d/getdomains warm`.

При наличии opkg плейбук устанавливает недостающие curl, Stubby и dnsmasq-full
из настроенных источников. Перед заменой стандартного dnsmasq он скачивает
оба пакета. Для других менеджеров пакетов установите зависимости заранее.
Нужен Stubby на 127.0.0.1:5453. Применение может кратковременно прервать DNS.

Во время применения не редактируйте UCI параллельно. Плейбук проверяет
маршруты, DNS, правила firewall и свежее рукопожатие через вторую SSH-команду.
До подтверждения изменения UCI остаются неподтверждёнными. При ошибке
или обрыве связи процесс на роутере восстанавливает затронутые файлы и
отменяет подготовленные изменения UCI. После обрыва дождитесь исчезновения
`/tmp/openwrt-awg-apply`. Таймер отката зависит от числа источников и имён
для прогрева и составляет минимум 180 секунд. Установка пакетов предшествует этому этапу и не
откатывается таймером. При отключении питания полагайтесь на свою резервную копию.

Для проверки кода запустите `python -m pip install pytest`, затем
`python -m pytest -q`. Для двух дополнительных тестов задайте
`TEST_OPENWRT` в формате `пользователь@адрес` с доступом по ключу.
Они используют изолированное дерево UCI в tmpfs и запуск `--check`.
Для проверки отказа туннеля задайте `AWG_TEST_IMAGE` с именем локального
Linux-образа Docker, содержащего sh, iproute2, nftables и Python 3.
Тест создаёт интерфейсы внутри контейнера с `--network none` и `NET_ADMIN`.
Домашний туннель остаётся подключённым.

---

## Исходный проект itdoginfo

Ниже приведена исходная документация для других туннелей, старой роли Galaxy
и shell-установщика. Для описанного выше сценария используйте `setup.yml`
из этого форка.

[English role README](https://github.com/itdoginfo/domain-routing-openwrt/blob/master/README.EN.md)

# Описание
Shell скрипт и [роль для Ansible](https://galaxy.ansible.com/ui/standalone/roles/itdoginfo/domain_routing_openwrt). Автоматизируют настройку роутера на OpenWrt для роутинга по доменам и спискам IP-адресов.

Полное описание происходящего:
- [Статья на хабре](https://habr.com/ru/articles/767464/)
- [Копия в моём блоге](https://itdog.info/tochechnyj-obhod-blokirovok-po-domenam-na-routere-s-openwrt/)

# Скрипт для установки
```
sh <(wget -O - https://raw.githubusercontent.com/itdoginfo/domain-routing-openwrt/master/getdomains-install.sh)
```

# Скрипт для удаления
```
sh <(wget -O - https://raw.githubusercontent.com/itdoginfo/domain-routing-openwrt/refs/heads/master/getdomains-uninstall.sh)
```

## AmneziaWG
Через этот скрипт можно установить Amnezia wireguard. Скрипт проверяет наличие пакетов под вашу платформу в [стороннем репозитории](https://github.com/Slava-Shchipunov/awg-openwrt/releases), так как в официальном репозитории OpenWRT они отсутствуют, и автоматически их устанавливает.

Если вам нужно установить только AWG, воспользуйтесь скриптом в репозитории: https://github.com/Slava-Shchipunov/awg-openwrt

Если подходящих пакетов нет, перед настройкой необходимо будет самостоятельно [собрать бинарники AmneziaWG](https://github.com/itdoginfo/domain-routing-openwrt/wiki/Amnezia-WG-Build) для своего устройства и установить их.

## Скрипт для проверки конфигурации
Написан для OpenWrt 23.05 и 22.03. На 21.02 работает только половина проверок.

[x] - не обязательно означает, что эта часть не работает. Но это повод для ручной проверки.

### Запуск
```
wget -O - https://raw.githubusercontent.com/itdoginfo/domain-routing-openwrt/master/getdomains-check.sh | sh
```

По-умолчанию запускается на русском языке. Если нужно запустить на английском, то после `sh` нужно добавить `-s --lang en`. Аналогично для проверок на подмену DNS и создания дампа.

```
wget -O - https://raw.githubusercontent.com/itdoginfo/domain-routing-openwrt/master/getdomains-check.sh | sh -s --lang en
```

### Запустить с проверкой на подмену DNS
```
wget -O - https://raw.githubusercontent.com/itdoginfo/domain-routing-openwrt/master/getdomains-check.sh | sh -s dns
```

### Запустить с созданием dump
Все чувствительные переменные затираются.

```
wget -O - https://raw.githubusercontent.com/itdoginfo/domain-routing-openwrt/master/getdomains-check.sh | sh -s dump
```

Поиск ошибок вручную: https://habr.com/ru/post/702388/

# Ansible
Установить роль
```
ansible-galaxy role install itdoginfo.domain_routing_openwrt
```

Примеры playbooks

Wireguard, only domains, stubby, Russia, acces from wg network (пример 192.168.80.0/24), host 192.168.1.1
```
- hosts: 192.168.1.1
  remote_user: root

  roles:
    - itdoginfo.domain_routing_openwrt

  vars:
    tunnel: wg
    dns_encrypt: stubby
    country: russia-inside

    wg_server_address: wg-server-host
    wg_private_key: privatekey-client
    wg_public_key: publickey-client
    wg_preshared_key: presharedkey-client
    wg_listen_port: 51820
    wg_client_port: 51820
    wg_client_address: ip-client

    wg_access: true
    wg_access_network: wg-network
```

Sing-box, stubby, Russia
```
- hosts: 192.168.1.1
  remote_user: root

  roles:
    - itdoginfo.domain_routing_openwrt

  vars:
    tunnel: singbox
    dns_encrypt: stubby
    country: russia-inside

  tasks:
  - name: sing-box config
    template:
      src: "templates/openwrt-sing-box-json.j2"
      dest: "/etc/sing-box/config.json"
      mode: 0644
    notify:
      - Restart sing-box
      - Restart network
```

В inventory файле роутер обязательно должен быть в группе `[openwrt]`
```
[openwrt]
192.168.1.1
```

Для работы Ansible c OpenWrt необходимо, чтоб было выполнено одно из условий:
- Отсутствие пароля для root (не рекомендуется)
- Настроен доступ через публичный SSH-ключ в [конфиге dropbear](https://openwrt.org/docs/guide-user/security/dropbear.public-key.auth)

После выполнения playbook роутер сразу начнёт роутить необходмые домены в туннель/прокси.

Если у вас были ошибки и они исправились при повторном запуске playbook, но при этом роутинг не заработал, сделайте рестарт сети и скрипта:
```
service network restart
service getdomains start
```

Тестировалось с
- Ansible 2.10.8
- OpenWrt 21.02.7
- OpenWrt 22.03.5
- OpenWrt 23.05.2

## Выбор туннеля
- Wireguard настраивается автоматически через переменные
- OpenVPN устанавливается пакет, настраивается роутинг и зона. Само подключение (скопировать конфиг и перезапустить openvpn) нужно [настроить вручную](https://itdog.info/nastrojka-klienta-openvpn-na-openwrt/)
- Sing-box устанавливает пакет, настраивается роутинг и зона. Также кладётся темплейт в `/etc/sing-box/config.json`. [Нужно настроить](https://habr.com/ru/articles/767458/) `config.json` и сделать `service sing-box restart`
Не работает под 21ой версией. Поэтому при его выборе playbook выдаст ошибку.
Для 22ой версии нужно установить пакет вручную.
- tun2socks настраивается только роутинг и зона. Всё остальное нужно настроить вручную

Для **tunnel** шесть возможных значений:
- wg
- openvpn
- singbox
- tun2socks

В случае использования WG:
```
    wg_server_address: wg-server-host
    wg_private_key: privatekey-client
    wg_public_key: publickey-client
    wg_preshared_key: presharedkey-client
    wg_client_port: 51820
    wg_client_address: ip-client
```

Если ваш wg сервер не использует `preshared_key`, то просто не задавайте её.

**wg_access** и **wg_access_network** для доступа к роутеру через WG. Переменная wg_access_network должна иметь значение подсети, например 192.168.10.0/24.
```
    wg_access_network: wg-network
    wg_access: true
```

## Шифрование DNS
Если ваш провайдер не подменяет DNS-запросы, ничего устанавливать не нужно.

Для **dns_encrypt** три возможных значения:
- dnscrypt
- stubby
- false/закомментировано - пропуск, ничего не устанавливается и не настраивается

## Выбор страны
Выбор списка доменов.
Для **county** три [возможных значения](https://github.com/itdoginfo/allow-domains):
- russia-inside
- russia-outside
- ukraine

## Списки IP-адресов
Списки IP-адресов берутся с [antifilter.download](https://antifilter.download/)
Переменные **list_** обозначают, какие списки нужно установить. true - установить, false - не устанавливать и удалить, если уже есть

Доступные переменные
```
  list_domains: true
  list_subnet: false
  list_ip: falses
  list_community: false
```

Я советую использовать только домены
```
    list_domains: true
```
Если вам требуются списки IP-адресов, они также поддерживаются.

При использовании **list_domains** нужен пакет dnsmasq-full.

Для 23.05 dnsmasq-full устанавливается автоматически.

Для OpenWrt 22.03 версия dnsmasq-full должна быть => 2.87, её нет в официальном репозитории, но можно установить из dev репозитория. Если это условие не выполнено, плейбук завершится с ошибкой.

[Инструкция для OpenWrt 22.03](https://t.me/itdoginf/12)

[Инструкция для OpenWrt 21.02](https://t.me/itdoginfo/8)

## Текстовый редактор nano
Устанавливается по умолчанию. Можно выключить
```
  nano: false
```

---

[Telegram-канал с обновлениями](https://t.me/+lW1HmBO_Fa00M2Iy)
