import json
import re


COMMAND = '/yeucau'
REGISTER_COMMAND = '/ghidanh'
UPDATE_CATALOG_COMMAND = '/updateCatalog'
EVENT_TYPE = 'im.message.receive_v1'
MAX_MESSAGE = 4000


def intake_control(text):
    parts = text.split(maxsplit=1)
    return bool(parts and parts[0] in {'/chot', '/chon'})


def normalize(payload, *, app_id, chat_id):
    header, event = payload.get('header') or {}, payload.get('event') or {}
    message, sender = event.get('message') or {}, event.get('sender') or {}
    message_chat = message.get('chat_id')
    message_id = message.get('message_id')
    if (header.get('event_type') != EVENT_TYPE or header.get('app_id') != app_id
            or sender.get('sender_type') != 'user' or message.get('chat_type') != 'group'
            or not isinstance(message_chat, str) or not message_chat or (chat_id and message_chat != chat_id)
            or message.get('message_type') != 'text'
            or not isinstance(message_id, str) or not message_id):
        return None
    try:
        content = json.loads(message['content'])
    except (KeyError, TypeError, ValueError):
        return None
    text = content.get('text') if isinstance(content, dict) else None
    if not isinstance(text, str):
        return None
    text = re.sub(r'^(?:@_user_\d+\s*)+', '', text.strip())
    parts = text.split(maxsplit=1)
    starts_request = bool(parts and parts[0] == COMMAND)
    registers_user = text == REGISTER_COMMAND
    updates_catalog = bool(parts and parts[0] == UPDATE_CATALOG_COMMAND)
    if starts_request:
        text = parts[1].strip() if len(parts) == 2 else ''
    parent_id, root_id, thread_id = (
        value if isinstance(value, str) and value else None
        for value in (message.get(key) for key in ('parent_id', 'root_id', 'thread_id'))
    )
    if not text or len(text) > MAX_MESSAGE or not (
            starts_request or registers_user or updates_catalog or parent_id or root_id or thread_id):
        return None
    try:
        text.encode('utf-8')
    except UnicodeEncodeError:
        return None
    event_id = header.get('event_id')
    sender_ids = sender.get('sender_id') or {}
    open_id = sender_ids.get('open_id') if isinstance(sender_ids, dict) else None
    tenant_key = sender.get('tenant_key') or header.get('tenant_key')
    return {
        'event_id': event_id if isinstance(event_id, str) and event_id else message_id,
        'message_id': message_id, 'chat_id': message_chat, 'message': text,
        'starts_request': starts_request, 'parent_id': parent_id, 'root_id': root_id, 'thread_id': thread_id,
        'registers_user': registers_user,
        'updates_catalog': updates_catalog,
        'sender_open_id': open_id if isinstance(open_id, str) and 0 < len(open_id) <= 256 else None,
        'tenant_key': tenant_key if isinstance(tenant_key, str) and 0 < len(tenant_key) <= 256 else None,
    }


class ReplyRejected(Exception):
    pass


class LarkTransport:
    def __init__(self, app_id, secret):
        import lark_oapi as sdk

        self.sdk = sdk
        self.app_id = app_id
        self.secret = secret
        self.state = 'waiting'
        self.client = (sdk.Client.builder().app_id(app_id).app_secret(secret)
                       .domain(sdk.LARK_DOMAIN).timeout(10).log_level(sdk.LogLevel.CRITICAL).build())

    def user_name(self, open_id):
        from lark_oapi.api.contact.v3 import GetUserRequest

        result = self.client.contact.v3.user.get(
            GetUserRequest.builder().user_id(open_id).user_id_type('open_id').build()
        )
        if not result.success():
            return None
        user = getattr(result.data, 'user', None)
        name = getattr(user, 'name', None) or getattr(user, 'en_name', None)
        return name.strip() if isinstance(name, str) and name.strip() else None

    def listen(self, ingest):
        sdk = self.sdk

        def receive(data):
            self.state = 'receiving'
            ingest(json.loads(sdk.JSON.marshal(data)))

        dispatcher = (sdk.EventDispatcherHandler.builder('', '')
                      .register_p2_im_message_receive_v1(receive).build())
        ws = sdk.ws.Client(self.app_id, self.secret, domain=sdk.LARK_DOMAIN,
                           event_handler=dispatcher, log_level=sdk.LogLevel.CRITICAL)
        ws.on_reconnecting = lambda: setattr(self, 'state', 'reconnecting')
        ws.on_reconnected = lambda: setattr(self, 'state', 'waiting')
        try:
            ws.start()
        except Exception as error:
            self.state = 'error'
            print(f'Lark WebSocket: {type(error).__name__}', flush=True)

    def reply(self, message_id, reply_key, text):
        from lark_oapi.api.im.v1 import ReplyMessageRequest, ReplyMessageRequestBody

        # Treat generated text as literal content so it cannot create Lark @mentions.
        content = json.dumps({'text': text.replace('<', '‹').replace('>', '›')}, ensure_ascii=False)
        body = (ReplyMessageRequestBody.builder().msg_type('text').content(content)
                .reply_in_thread(True).uuid(reply_key).build())
        result = self.client.im.v1.message.reply(
            ReplyMessageRequest.builder().message_id(message_id).request_body(body).build()
        )
        if not result.success():
            raise ReplyRejected(f'Lark trả mã lỗi {result.code} khi gửi tin.')
        reply_id = getattr(result.data, 'message_id', None)
        if not reply_id:
            raise RuntimeError('Lark response missing message_id')
        return reply_id, getattr(result.data, 'thread_id', None)
