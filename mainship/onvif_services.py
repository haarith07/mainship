"""ONVIF device + Media2 services and WS-Discovery, so a VMS can find mainship's metadata streams by itself.

Started by the `onvif` output (mainship/onvif.py) unless `services: false`:

    http://<host>:<http_port>/onvif/device_service    Device: GetSystemDateAndTime, GetDeviceInformation, GetServices,
                                                       GetServiceCapabilities, GetCapabilities, GetScopes
    http://<host>:<http_port>/onvif/media2_service    Media2: GetServiceCapabilities, GetProfiles, GetMetadataConfigurations,
                                                       GetStreamUri
    http://<host>:<http_port>/onvif/event_service     Events: CreatePullPointSubscription, PullMessages, Renew, Unsubscribe,
                                                       GetEventProperties, SetSynchronizationPoint. One topic,
                                                       tns1:RuleEngine/mainship/DroneAlert: State true while an alert is open,
                                                       per camera that sees it (Source VideoSource = camera id)
    http://<host>:<http_port>/onvif/analytics_service Analytics (read-only): the DroneDetector module and DroneAlert rule per
                                                       camera, GetSupportedMetadata with a sample frame
    WS-Discovery on 239.255.255.250:3702              answers Probe with this device's address and scopes

One media profile per camera, holding only a metadata configuration (the VMS records the cameras' video directly).
GetStreamUri returns that camera's rtsp://.../mainship/<camera id> metadata stream. Requests need a WS-Security
UsernameToken (digest) with the output's username/password, except GetSystemDateAndTime, as ONVIF requires.
Nothing here can change any setting: every other operation answers ActionNotSupported. mainship only detects and reports.
"""
import base64, hashlib, hmac, re, socket, struct, threading, time, uuid
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from xml.etree import ElementTree as ET

S12 = "http://www.w3.org/2003/05/soap-envelope"
TDS = "http://www.onvif.org/ver10/device/wsdl"
TR2 = "http://www.onvif.org/ver20/media/wsdl"
TT = "http://www.onvif.org/ver10/schema"
WSSE = "http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-wssecurity-secext-1.0.xsd"
WSU = "http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-wssecurity-utility-1.0.xsd"
WSD = "http://schemas.xmlsoap.org/ws/2005/04/discovery"
WSA = "http://schemas.xmlsoap.org/ws/2004/08/addressing"
TAN = "http://www.onvif.org/ver20/analytics/wsdl"
MS = "urn:mainship:analytics"         # namespace of mainship's analytics module and rule types
TEV = "http://www.onvif.org/ver10/events/wsdl"
WSNT = "http://docs.oasis-open.org/wsn/b-2"
WSA10 = "http://www.w3.org/2005/08/addressing"
WSTOP = "http://docs.oasis-open.org/wsn/t-1"
TNS1 = "http://www.onvif.org/ver10/topics"
TOPIC = "tns1:RuleEngine/mainship/DroneAlert"
DIALECT = "http://www.onvif.org/ver10/tev/topicExpression/ConcreteSet"
MCAST = ("239.255.255.250", 3702)
from . import __version__ as VERSION


def _esc(s): return str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def local_ip():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.connect(("10.255.255.255", 1)); ip = s.getsockname()[0]; s.close(); return ip
    except OSError: return "127.0.0.1"


def envelope(body, header=""):
    return (f'<?xml version="1.0" encoding="UTF-8"?><s:Envelope xmlns:s="{S12}" xmlns:tds="{TDS}" xmlns:tr2="{TR2}" xmlns:tt="{TT}" '
            f'xmlns:tev="{TEV}" xmlns:tan="{TAN}" xmlns:ms="{MS}" xmlns:wsnt="{WSNT}" xmlns:wsa="{WSA10}" xmlns:wstop="{WSTOP}" xmlns:tns1="{TNS1}">'
            f'<s:Header>{header}</s:Header><s:Body>{body}</s:Body></s:Envelope>')


def iso(t=None):
    return datetime.fromtimestamp(time.time() if t is None else t, timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def duration_s(text, default):
    """xs:duration like PT60S, PT1M30S, PT1H -> seconds (only the time part, which is what ONVIF clients send)."""
    m = re.fullmatch(r"P(?:T(?:(\d+(?:\.\d+)?)H)?(?:(\d+(?:\.\d+)?)M)?(?:(\d+(?:\.\d+)?)S)?)?", (text or "").strip())
    if not m or not text: return default
    h, mi, se = (float(x or 0) for x in m.groups())
    return h * 3600 + mi * 60 + se


def alert_message(ev, op="Changed"):
    """One ONVIF event message (tt:Message) for a mainship alert on one camera: State true while the alert is open."""
    return (f'<wsnt:NotificationMessage><wsnt:Topic Dialect="{DIALECT}">{TOPIC}</wsnt:Topic><wsnt:Message>'
            f'<tt:Message UtcTime="{iso(ev["t"])}" PropertyOperation="{op}"><tt:Source>'
            f'<tt:SimpleItem Name="VideoSource" Value="{_esc(ev["camera"])}"/></tt:Source>'
            f'<tt:Key><tt:SimpleItem Name="AlertId" Value="{int(ev["alert"])}"/></tt:Key><tt:Data>'
            f'<tt:SimpleItem Name="State" Value="{"true" if ev["state"] else "false"}"/>'
            f'<tt:SimpleItem Name="ObjectId" Value="{int(ev["target"])}"/>'
            f'<tt:SimpleItem Name="Type" Value="{_esc(ev.get("type") or "unknown")}"/>'
            f'<tt:SimpleItem Name="Confidence" Value="{float(ev.get("confidence") or 0):.3f}"/>'
            f'</tt:Data></tt:Message></wsnt:Message></wsnt:NotificationMessage>')


class _Sub:
    def __init__(self, sid, until): self.id, self.until, self.q, self.cv = sid, until, [], threading.Condition()


def fault(code, sub, text):
    return envelope(f'<s:Fault><s:Code><s:Value>s:{code}</s:Value><s:Subcode><s:Value xmlns:ter="http://www.onvif.org/ver10/error">ter:{sub}</s:Value>'
                    f'</s:Subcode></s:Code><s:Reason><s:Text xml:lang="en">{_esc(text)}</s:Text></s:Reason></s:Fault>')


class SoapFault(Exception):
    def __init__(self, sub, text): super().__init__(text); self.sub = sub


_seen_nonces = {}; _nonce_lock = threading.Lock()


def check_username_token(root, user, pw, max_age_s=300):
    """WS-Security UsernameToken with PasswordDigest = Base64(SHA1(nonce + created + password))."""
    tok = root.find(f".//{{{WSSE}}}UsernameToken")
    if tok is None: return False
    u = tok.findtext(f"{{{WSSE}}}Username"); p = tok.find(f"{{{WSSE}}}Password")
    n = tok.findtext(f"{{{WSSE}}}Nonce") or ""; c = tok.findtext(f"{{{WSU}}}Created") or ""
    if u != user or p is None: return False
    if (p.get("Type") or "").endswith("#PasswordText"): return hmac.compare_digest(p.text or "", pw)
    try:
        created = datetime.fromisoformat(c.replace("Z", "+00:00"))
        if abs((datetime.now(timezone.utc) - created).total_seconds()) > max_age_s: return False
        want = base64.b64encode(hashlib.sha1(base64.b64decode(n) + c.encode() + pw.encode()).digest()).decode()
    except Exception: return False
    if not hmac.compare_digest(want, (p.text or "").strip()): return False
    with _nonce_lock:                        # a captured request cannot be replayed within the time window
        now = time.time()
        if len(_seen_nonces) > 10000:
            for k in [k for k, t in _seen_nonces.items() if now - t > max_age_s]: _seen_nonces.pop(k)
        if n in _seen_nonces: return False
        _seen_nonces[n] = now
    return True


class OnvifServices:
    def __init__(self, cfg, cameras, rtsp_port, site_name=None):
        self.cfg, self.cameras, self.rtsp_port = cfg, list(cameras), rtsp_port
        self.user, self.pw = cfg.get("username"), cfg.get("password")
        self.host = cfg.get("advertise_host") or local_ip()
        self.site = site_name or "site"
        self.uuid = str(uuid.uuid5(uuid.NAMESPACE_URL, f"mainship-onvif:{self.site}"))
        self.subs = {}; self.sublock = threading.Lock(); self.active = {}    # (alert, camera) -> last event, for Initialized
        outer = self

        class H(BaseHTTPRequestHandler):
            def do_POST(self):
                n = min(int(self.headers.get("Content-Length", 0) or 0), 262144)
                code, body = outer.handle(self.path, self.rfile.read(n), self.headers.get("Host"))
                b = body.encode("utf-8")
                self.send_response(code); self.send_header("Content-Type", "application/soap+xml; charset=utf-8")
                self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
            def log_message(self, *a): pass

        self.http = ThreadingHTTPServer((cfg.get("bind", "0.0.0.0"), int(cfg.get("http_port", 8090))), H)
        self.http.daemon_threads = True
        self.http_port = self.http.server_address[1]
        threading.Thread(target=self.http.serve_forever, daemon=True).start()
        self.disc = None
        if cfg.get("discovery", True):
            try: self.disc = self._discovery_socket(); threading.Thread(target=self._discovery, daemon=True).start()
            except OSError: self.disc = None                    # no multicast here: the VMS can still add the address by hand

    def xaddr(self, svc, host=None): return f"http://{host or f'{self.host}:{self.http_port}'}/onvif/{svc}"

    def scopes(self):
        return ["onvif://www.onvif.org/Profile/M", "onvif://www.onvif.org/type/analytics", f"onvif://www.onvif.org/name/mainship",
                f"onvif://www.onvif.org/hardware/mainship", f"onvif://www.onvif.org/location/{re.sub(r'[^A-Za-z0-9._-]+', '_', self.site)}"]

    # ---------- SOAP ----------
    def handle(self, path, raw, host_header=None):
        try: root = ET.fromstring(raw)
        except ET.ParseError: return 400, fault("Sender", "WellFormed", "Not well-formed XML")
        body = root.find(f"{{{S12}}}Body")
        if body is None or len(body) == 0: return 400, fault("Sender", "WellFormed", "No SOAP 1.2 body")
        op = body[0]; ns, name = op.tag[1:].split("}", 1) if op.tag.startswith("{") else ("", op.tag)
        if not (ns == TDS and name == "GetSystemDateAndTime") and self.user and not check_username_token(root, self.user, self.pw or ""):
            return 400, fault("Sender", "NotAuthorized", "Sender not authorized")
        host = host_header if host_header and re.fullmatch(r"[A-Za-z0-9.\-:\[\]]+", host_header) else None
        pre = {TDS: "d", TR2: "m", TEV: "e", WSNT: "n", TAN: "a"}.get(ns, "x")
        f = getattr(self, f"{pre}_{name}", None)
        if f is None: return 400, fault("Receiver", "ActionNotSupported", f"{name} is not supported: mainship only detects and reports")
        try: return 200, envelope(f(op, host, path) if pre in "en" else f(op, host))
        except SoapFault as e: return 400, fault("Sender", e.sub, str(e))

    def d_GetSystemDateAndTime(self, op, host):
        t = datetime.now(timezone.utc)
        return (f"<tds:GetSystemDateAndTimeResponse><tds:SystemDateAndTime><tt:DateTimeType>NTP</tt:DateTimeType>"
                f"<tt:DaylightSavings>false</tt:DaylightSavings><tt:TimeZone><tt:TZ>UTC0</tt:TZ></tt:TimeZone><tt:UTCDateTime>"
                f"<tt:Time><tt:Hour>{t.hour}</tt:Hour><tt:Minute>{t.minute}</tt:Minute><tt:Second>{t.second}</tt:Second></tt:Time>"
                f"<tt:Date><tt:Year>{t.year}</tt:Year><tt:Month>{t.month}</tt:Month><tt:Day>{t.day}</tt:Day></tt:Date>"
                f"</tt:UTCDateTime></tds:SystemDateAndTime></tds:GetSystemDateAndTimeResponse>")

    def d_GetDeviceInformation(self, op, host):
        return (f"<tds:GetDeviceInformationResponse><tds:Manufacturer>mainship (open source)</tds:Manufacturer><tds:Model>mainship</tds:Model>"
                f"<tds:FirmwareVersion>{VERSION}</tds:FirmwareVersion><tds:SerialNumber>{self.uuid}</tds:SerialNumber>"
                f"<tds:HardwareId>mainship</tds:HardwareId></tds:GetDeviceInformationResponse>")

    def _dev_caps(self):
        return ('<tds:Network IPFilter="false" ZeroConfiguration="false" IPVersion6="false" DynDNS="false"/>'
                '<tds:Security UsernameToken="true" HttpDigest="false"/>'
                '<tds:System DiscoveryResolve="false" DiscoveryBye="false" RemoteDiscovery="false" SystemBackup="false" SystemLogging="false"/>')

    def _media_caps(self):
        return ('<tr2:ProfileCapabilities MaximumNumberOfProfiles="%d" ConfigurationsSupported="Analytics Metadata"/>'
                '<tr2:StreamingCapabilities RTSPStreaming="true" RTPMulticast="false" RTP_RTSP_TCP="true"/>' % len(self.cameras))

    def d_GetServices(self, op, host):
        inc = (op.findtext(f"{{{TDS}}}IncludeCapability") or "false").strip() == "true"
        def svc(ns, path, caps, major, minor):
            c = f"<tds:Capabilities>{caps}</tds:Capabilities>" if inc else ""
            return (f"<tds:Service><tds:Namespace>{ns}</tds:Namespace><tds:XAddr>{self.xaddr(path, host)}</tds:XAddr>{c}"
                    f"<tds:Version><tt:Major>{major}</tt:Major><tt:Minor>{minor}</tt:Minor></tds:Version></tds:Service>")
        return ("<tds:GetServicesResponse>"
                + svc(TDS, "device_service", f"<tds:Capabilities>{self._dev_caps()}</tds:Capabilities>", 2, 60)
                + svc(TR2, "media2_service", f"<tr2:Capabilities>{self._media_caps()}</tr2:Capabilities>", 2, 60)
                + svc(TEV, "event_service", f"<tev:Capabilities {self._event_caps()}/>", 2, 60)
                + svc(TAN, "analytics_service", f"<tan:Capabilities {self._an_caps()}/>", 2, 60)
                + "</tds:GetServicesResponse>")

    def d_GetServiceCapabilities(self, op, host):
        return f"<tds:GetServiceCapabilitiesResponse><tds:Capabilities>{self._dev_caps()}</tds:Capabilities></tds:GetServiceCapabilitiesResponse>"

    def d_GetCapabilities(self, op, host):
        return (f"<tds:GetCapabilitiesResponse><tds:Capabilities><tt:Device><tt:XAddr>{self.xaddr('device_service', host)}</tt:XAddr>"
                "<tt:Network><tt:IPFilter>false</tt:IPFilter><tt:ZeroConfiguration>false</tt:ZeroConfiguration><tt:IPVersion6>false</tt:IPVersion6>"
                "<tt:DynDNS>false</tt:DynDNS></tt:Network><tt:System><tt:DiscoveryResolve>false</tt:DiscoveryResolve><tt:DiscoveryBye>false</tt:DiscoveryBye>"
                "<tt:RemoteDiscovery>false</tt:RemoteDiscovery><tt:SystemBackup>false</tt:SystemBackup><tt:SystemLogging>false</tt:SystemLogging>"
                "<tt:FirmwareUpgrade>false</tt:FirmwareUpgrade><tt:SupportedVersions><tt:Major>2</tt:Major><tt:Minor>60</tt:Minor></tt:SupportedVersions>"
                "</tt:System><tt:IO><tt:InputConnectors>0</tt:InputConnectors><tt:RelayOutputs>0</tt:RelayOutputs></tt:IO>"
                "<tt:Security><tt:TLS1.1>false</tt:TLS1.1><tt:TLS1.2>false</tt:TLS1.2><tt:OnboardKeyGeneration>false</tt:OnboardKeyGeneration>"
                "<tt:AccessPolicyConfig>false</tt:AccessPolicyConfig><tt:X.509Token>false</tt:X.509Token><tt:SAMLToken>false</tt:SAMLToken>"
                "<tt:KerberosToken>false</tt:KerberosToken><tt:RELToken>false</tt:RELToken></tt:Security></tt:Device>"
                "</tds:Capabilities></tds:GetCapabilitiesResponse>")

    def d_GetScopes(self, op, host):
        return "<tds:GetScopesResponse>" + "".join(
            f"<tds:Scopes><tt:ScopeDef>Fixed</tt:ScopeDef><tt:ScopeItem>{_esc(s)}</tt:ScopeItem></tds:Scopes>" for s in self.scopes()) + "</tds:GetScopesResponse>"

    def m_GetServiceCapabilities(self, op, host):
        return f"<tr2:GetServiceCapabilitiesResponse><tr2:Capabilities>{self._media_caps()}</tr2:Capabilities></tr2:GetServiceCapabilitiesResponse>"

    def _meta(self, cam):
        return (f'<tt:Name>mainship {_esc(cam)} metadata</tt:Name><tt:UseCount>1</tt:UseCount><tt:Analytics>true</tt:Analytics>'
                "<tt:Multicast><tt:Address><tt:Type>IPv4</tt:Type><tt:IPv4Address>0.0.0.0</tt:IPv4Address></tt:Address>"
                "<tt:Port>0</tt:Port><tt:TTL>1</tt:TTL><tt:AutoStart>false</tt:AutoStart></tt:Multicast><tt:SessionTimeout>PT60S</tt:SessionTimeout>")

    def _analytics(self, cam, tag="tt:Configurations"):
        """VideoAnalyticsConfiguration for one camera: the detector module and the alert rule, both fixed (read-only)."""
        return (f'<{tag} token="analytics_{_esc(cam)}"><tt:Name>mainship {_esc(cam)} analytics</tt:Name><tt:UseCount>1</tt:UseCount>'
                f'<tt:AnalyticsEngineConfiguration>{self._module()}</tt:AnalyticsEngineConfiguration>'
                f'<tt:RuleEngineConfiguration>{self._rule()}</tt:RuleEngineConfiguration></{tag}>')

    def _module(self, tag="tt:AnalyticsModule"):
        return (f'<{tag} Name="DroneDetector" Type="ms:DroneDetector"><tt:Parameters>'
                '<tt:SimpleItem Name="DetectOnly" Value="true"/><tt:SimpleItem Name="ObjectType" Value="Drone"/></tt:Parameters></' + tag + '>')

    def _rule(self, tag="tt:Rule"):
        return (f'<{tag} Name="DroneAlert" Type="ms:DroneAlertRule"><tt:Parameters>'
                '<tt:SimpleItem Name="Topic" Value="tns1:RuleEngine/mainship/DroneAlert"/></tt:Parameters></' + tag + '>')

    def m_GetAnalyticsConfigurations(self, op, host):
        ct = op.findtext(f"{{{TR2}}}ConfigurationToken"); pt = op.findtext(f"{{{TR2}}}ProfileToken")
        cams = [c for c in self.cameras if (ct is None or ct == f"analytics_{c}") and (pt is None or pt == f"mainship_{c}")]
        return "<tr2:GetAnalyticsConfigurationsResponse>" + "".join(self._analytics(c, "tr2:Configurations") for c in cams) + \
            "</tr2:GetAnalyticsConfigurationsResponse>"

    # ---------- analytics service (read-only) ----------
    def _an_caps(self):
        return 'RuleSupport="true" AnalyticsModuleSupport="true" RuleOptionsSupported="false" AnalyticsModuleOptionsSupported="false" SupportedMetadata="true"'

    def _an_cam(self, op):
        cam = self._cam(op.findtext(f"{{{TAN}}}ConfigurationToken"), "analytics_")
        if cam is None: raise SoapFault("NoConfig", "No such analytics configuration")
        return cam

    def a_GetServiceCapabilities(self, op, host, path=None):
        return f"<tan:GetServiceCapabilitiesResponse><tan:Capabilities {self._an_caps()}/></tan:GetServiceCapabilitiesResponse>"

    def _desc(self, tag, name, params, messages=""):
        items = "".join(f'<tt:SimpleItemDescription Name="{n}" Type="{t}"/>' for n, t in params)
        return f'<{tag} Name="{name}" fixed="true" maxInstances="1"><tt:Parameters>{items}</tt:Parameters>{messages}</{tag}>'

    def a_GetSupportedAnalyticsModules(self, op, host, path=None):
        self._an_cam(op)
        return ("<tan:GetSupportedAnalyticsModulesResponse><tan:SupportedAnalyticsModules>"
                + self._desc("tt:AnalyticsModuleDescription", "ms:DroneDetector", [("DetectOnly", "xs:boolean"), ("ObjectType", "xs:string")])
                + "</tan:SupportedAnalyticsModules></tan:GetSupportedAnalyticsModulesResponse>")

    def a_GetAnalyticsModules(self, op, host, path=None):
        self._an_cam(op)
        return f"<tan:GetAnalyticsModulesResponse>{self._module('tan:AnalyticsModule')}</tan:GetAnalyticsModulesResponse>"

    def a_GetSupportedRules(self, op, host, path=None):
        self._an_cam(op)
        si = lambda n, t: f'<tt:SimpleItemDescription Name="{n}" Type="{t}"/>'
        msg = (f'<tt:Messages IsProperty="true"><tt:Source>{si("VideoSource", "tt:ReferenceToken")}</tt:Source>'
               f'<tt:Key>{si("AlertId", "xs:int")}</tt:Key><tt:Data>{si("State", "xs:boolean")}{si("ObjectId", "xs:int")}'
               f'{si("Type", "xs:string")}{si("Confidence", "xs:float")}</tt:Data><tt:ParentTopic>tns1:RuleEngine/mainship/DroneAlert</tt:ParentTopic></tt:Messages>')
        return ("<tan:GetSupportedRulesResponse><tan:SupportedRules>"
                + self._desc("tt:RuleDescription", "ms:DroneAlertRule", [("Topic", "xs:string")], msg)
                + "</tan:SupportedRules></tan:GetSupportedRulesResponse>")

    def a_GetRules(self, op, host, path=None):
        self._an_cam(op)
        return f"<tan:GetRulesResponse>{self._rule('tan:Rule')}</tan:GetRulesResponse>"

    def a_GetSupportedMetadata(self, op, host, path=None):
        from .onvif import frame_xml
        sample = frame_xml([dict(target_id=1, confirmed=True, type_confidence=0.9, position={"lat": 0.0, "lon": 0.0, "alt_m": 0.0},
                                 boxes=[dict(camera="sample", left=0.45, top=0.45, right=0.55, bottom=0.55, confidence=0.9)])], "sample", 0)
        frame = re.search(r"<tt:Frame .*?</tt:Frame>", sample).group(0)
        return (f'<tan:GetSupportedMetadataResponse><tan:AnalyticsModule Type="ms:DroneDetector">'
                f'{frame.replace("<tt:Frame ", "<tan:SampleFrame ").replace("</tt:Frame>", "</tan:SampleFrame>")}'
                f'</tan:AnalyticsModule></tan:GetSupportedMetadataResponse>')

    def _cam(self, token, prefix):
        return token[len(prefix):] if token and token.startswith(prefix) and token[len(prefix):] in self.cameras else None

    def m_GetProfiles(self, op, host):
        want = op.findtext(f"{{{TR2}}}Token")
        cams = [c for c in self.cameras if want is None or want == f"mainship_{c}"]
        return "<tr2:GetProfilesResponse>" + "".join(
            f'<tr2:Profiles token="mainship_{_esc(c)}" fixed="true"><tr2:Name>mainship {_esc(c)}</tr2:Name><tr2:Configurations>'
            f'{self._analytics(c, "tr2:Analytics")}'
            f'<tr2:Metadata token="meta_{_esc(c)}" GeoLocation="true">{self._meta(c)}</tr2:Metadata></tr2:Configurations></tr2:Profiles>'
            for c in cams) + "</tr2:GetProfilesResponse>"

    def m_GetMetadataConfigurations(self, op, host):
        ct = op.findtext(f"{{{TR2}}}ConfigurationToken"); pt = op.findtext(f"{{{TR2}}}ProfileToken")
        cams = [c for c in self.cameras if (ct is None or ct == f"meta_{c}") and (pt is None or pt == f"mainship_{c}")]
        return "<tr2:GetMetadataConfigurationsResponse>" + "".join(
            f'<tr2:Configurations token="meta_{_esc(c)}" GeoLocation="true">{self._meta(c)}</tr2:Configurations>' for c in cams) + \
            "</tr2:GetMetadataConfigurationsResponse>"

    def m_GetStreamUri(self, op, host):
        cam = self._cam(op.findtext(f"{{{TR2}}}ProfileToken"), "mainship_")
        if cam is None: raise SoapFault("NoProfile", "No such profile")
        h = host.rsplit(":", 1)[0] if host and not host.startswith("[") else self.host   # the address the VMS used to reach us
        uri = f"rtsp://{h}:{self.rtsp_port}/mainship/{cam}"
        return f"<tr2:GetStreamUriResponse><tr2:Uri>{_esc(uri)}</tr2:Uri></tr2:GetStreamUriResponse>"

    # ---------- events (PullPoint) ----------
    def _event_caps(self):
        return ('WSSubscriptionPolicySupport="false" WSPullPointSupport="false" WSPausableSubscriptionManagerInterfaceSupport="false" '
                'MaxNotificationProducers="0" MaxPullPoints="10" PersistentNotificationStorage="false"')

    def publish(self, events):
        """Alert changes from the sink: [{alert, camera, state, target, type, confidence, t}]. Queued on every live subscription."""
        now = time.time()
        for ev in events:
            k = (ev["alert"], ev["camera"])
            if ev["state"]: self.active[k] = ev
            else: self.active.pop(k, None)
        msgs = [alert_message(ev) for ev in events]
        with self.sublock:
            for sid in [k for k, v in self.subs.items() if v.until < now]: self.subs.pop(sid)
            subs = list(self.subs.values())
        for sub in subs:
            with sub.cv:
                sub.q.extend(msgs); del sub.q[:-1000]; sub.cv.notify_all()

    def _sub(self, path):
        sid = (path or "").rstrip("/").rsplit("/", 1)[-1]
        with self.sublock: sub = self.subs.get(sid)
        if sub is None or sub.until < time.time(): raise SoapFault("ResourceUnknownFault", "No such subscription")
        return sub

    def e_GetServiceCapabilities(self, op, host, path):
        return f"<tev:GetServiceCapabilitiesResponse><tev:Capabilities {self._event_caps()}/></tev:GetServiceCapabilitiesResponse>"

    def e_CreatePullPointSubscription(self, op, host, path):
        with self.sublock:
            if len(self.subs) >= 10:
                now = time.time(); [self.subs.pop(k) for k, v in list(self.subs.items()) if v.until < now]
            if len(self.subs) >= 10: raise SoapFault("UnableToCreatePullPointFault", "Too many subscriptions")
            ttl = min(duration_s(op.findtext(f"{{{TEV}}}InitialTerminationTime"), 60), 3600)
            sub = _Sub(uuid.uuid4().hex, time.time() + ttl); self.subs[sub.id] = sub
        sub.q = [alert_message(ev, "Initialized") for ev in self.active.values()]   # what is true right now
        return (f"<tev:CreatePullPointSubscriptionResponse><tev:SubscriptionReference><wsa:Address>{self.xaddr('events/' + sub.id, host)}"
                f"</wsa:Address></tev:SubscriptionReference><wsnt:CurrentTime>{iso()}</wsnt:CurrentTime>"
                f"<wsnt:TerminationTime>{iso(sub.until)}</wsnt:TerminationTime></tev:CreatePullPointSubscriptionResponse>")

    def e_PullMessages(self, op, host, path):
        sub = self._sub(path)
        wait = min(duration_s(op.findtext(f"{{{TEV}}}Timeout"), 10), 60)
        limit = max(1, min(int(op.findtext(f"{{{TEV}}}MessageLimit") or 100), 1000))
        with sub.cv:
            if not sub.q: sub.cv.wait(timeout=wait)
            got, sub.q = sub.q[:limit], sub.q[limit:]
        return (f"<tev:PullMessagesResponse><tev:CurrentTime>{iso()}</tev:CurrentTime><tev:TerminationTime>{iso(sub.until)}"
                f"</tev:TerminationTime>{''.join(got)}</tev:PullMessagesResponse>")

    def e_SetSynchronizationPoint(self, op, host, path):
        sub = self._sub(path)
        with sub.cv: sub.q.extend(alert_message(ev, "Initialized") for ev in self.active.values()); sub.cv.notify_all()
        return "<tev:SetSynchronizationPointResponse/>"

    def e_GetEventProperties(self, op, host, path):
        si = lambda n, t: f'<tt:SimpleItemDescription Name="{n}" Type="{t}"/>'
        return ("<tev:GetEventPropertiesResponse><tev:TopicNamespaceLocation>http://www.onvif.org/onvif/ver10/topics/topicns.xml"
                "</tev:TopicNamespaceLocation><wsnt:FixedTopicSet>true</wsnt:FixedTopicSet><wstop:TopicSet><tns1:RuleEngine><mainship>"
                '<DroneAlert wstop:topic="true"><tt:MessageDescription IsProperty="true">'
                f'<tt:Source>{si("VideoSource", "tt:ReferenceToken")}</tt:Source><tt:Key>{si("AlertId", "xs:int")}</tt:Key>'
                f'<tt:Data>{si("State", "xs:boolean")}{si("ObjectId", "xs:int")}{si("Type", "xs:string")}{si("Confidence", "xs:float")}</tt:Data>'
                "</tt:MessageDescription></DroneAlert></mainship></tns1:RuleEngine></wstop:TopicSet>"
                f"<wsnt:TopicExpressionDialect>{DIALECT}</wsnt:TopicExpressionDialect>"
                "<wsnt:TopicExpressionDialect>http://docs.oasis-open.org/wsn/t-1/TopicExpression/Concrete</wsnt:TopicExpressionDialect>"
                "<tev:MessageContentFilterDialect>http://www.onvif.org/ver10/tev/messageContentFilter/ItemFilter</tev:MessageContentFilterDialect>"
                "<tev:MessageContentSchemaLocation>http://www.onvif.org/onvif/ver10/schema/onvif.xsd</tev:MessageContentSchemaLocation>"
                "</tev:GetEventPropertiesResponse>")

    def n_Renew(self, op, host, path):
        sub = self._sub(path)
        tt_ = (op.findtext(f"{{{WSNT}}}TerminationTime") or "").strip()
        try: ttl = datetime.fromisoformat(tt_.replace("Z", "+00:00")).timestamp() - time.time()    # an absolute time
        except ValueError: ttl = duration_s(tt_, 60)                                                # or a duration
        sub.until = time.time() + max(1.0, min(ttl, 3600))
        return f"<wsnt:RenewResponse><wsnt:TerminationTime>{iso(sub.until)}</wsnt:TerminationTime><wsnt:CurrentTime>{iso()}</wsnt:CurrentTime></wsnt:RenewResponse>"

    def n_Unsubscribe(self, op, host, path):
        sub = self._sub(path)
        with self.sublock: self.subs.pop(sub.id, None)
        return "<wsnt:UnsubscribeResponse/>"

    # ---------- WS-Discovery ----------
    def _discovery_socket(self):
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind(("", int(self.cfg.get("discovery_port", MCAST[1]))))
        s.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, struct.pack("4sl", socket.inet_aton(MCAST[0]), socket.INADDR_ANY))
        return s

    def probe_match(self, raw):
        """ProbeMatches for a Probe that asks for nothing, for NetworkVideoTransmitter or for an ONVIF Device; else None."""
        try: root = ET.fromstring(raw)
        except ET.ParseError: return None
        pr = root.find(f".//{{{WSD}}}Probe")
        if pr is None: return None
        types = (pr.findtext(f"{{{WSD}}}Types") or "").split()
        if types and not any(t.split(":")[-1] in ("NetworkVideoTransmitter", "Device") for t in types): return None
        mid = root.findtext(f".//{{{WSA}}}MessageID") or ""
        return (f'<?xml version="1.0" encoding="UTF-8"?><s:Envelope xmlns:s="{S12}" xmlns:a="{WSA}" xmlns:d="{WSD}" '
                f'xmlns:dn="http://www.onvif.org/ver10/network/wsdl" xmlns:tds="{TDS}"><s:Header>'
                f"<a:MessageID>uuid:{uuid.uuid4()}</a:MessageID><a:RelatesTo>{_esc(mid)}</a:RelatesTo>"
                "<a:To>http://schemas.xmlsoap.org/ws/2004/08/addressing/role/anonymous</a:To>"
                "<a:Action>http://schemas.xmlsoap.org/ws/2005/04/discovery/ProbeMatches</a:Action>"
                f'<d:AppSequence InstanceId="{int(time.time())}" MessageNumber="1"/></s:Header><s:Body><d:ProbeMatches><d:ProbeMatch>'
                f"<a:EndpointReference><a:Address>urn:uuid:{self.uuid}</a:Address></a:EndpointReference>"
                "<d:Types>dn:NetworkVideoTransmitter tds:Device</d:Types>"
                f"<d:Scopes>{' '.join(_esc(s) for s in self.scopes())}</d:Scopes>"
                f"<d:XAddrs>{self.xaddr('device_service')}</d:XAddrs><d:MetadataVersion>1</d:MetadataVersion>"
                "</d:ProbeMatch></d:ProbeMatches></s:Body></s:Envelope>")

    def _discovery(self):
        while True:
            try: raw, addr = self.disc.recvfrom(65536)
            except OSError: return
            m = self.probe_match(raw)
            if m:
                try: self.disc.sendto(m.encode(), addr)
                except OSError: pass

    def close(self):
        self.http.shutdown(); self.http.server_close()
        if self.disc: self.disc.close()
