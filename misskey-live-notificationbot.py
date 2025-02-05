from aiohttp import ClientWebSocketResponse
from cogs.modules import setting
from logging import basicConfig, getLogger, StreamHandler, FileHandler, Formatter, NOTSET
from datetime import timedelta, timezone
from mipa.ext.commands.bot import Bot
import os, datetime, asyncio

# 時間
JST = timezone(timedelta(hours=9), 'JST')
now = datetime.datetime.now(JST)
DIR_NAME = './Log'

# ストリームハンドラの設定
stream_handler = StreamHandler()
stream_handler.setLevel(setting.LOG_LEVEL)
stream_handler.setFormatter(Formatter("%(asctime)s@ %(name)s [%(levelname)s] %(funcName)s: %(message)s"))

# 保存先の有無チェック
if not os.path.isdir(DIR_NAME):
    os.makedirs(DIR_NAME, exist_ok=True)

# ファイルハンドラの設定
file_handler = FileHandler(
    f"{DIR_NAME}/{now:%Y%m%d_%H%M%S}.log"
)
file_handler.setLevel(setting.LOG_LEVEL)
file_handler.setFormatter(
    Formatter("%(asctime)s@ %(name)s [%(levelname)s] %(funcName)s: %(message)s")
)

# ルートロガーの設定
basicConfig(level=NOTSET, handlers=[stream_handler, file_handler])

LOG = getLogger('live-notification-bot')

# 読み込むCogの名前を格納しておく。
INITIAL_EXTENSIONS = [
    'cogs.livenotificationcog'
    , 'cogs.webservercog'
]

class MyBot(Bot):
    def __init__(self):
        super().__init__()

    async def _connect_channel(self):
        await self.router.connect_channel(['main', 'global'])

    async def on_ready(self, ws: ClientWebSocketResponse):
        print('Logged in ', self.user.username)
        await self._connect_channel()
        for cog in INITIAL_EXTENSIONS:
            await self.load_extension(cog)

    async def on_reconnect(self, ws: ClientWebSocketResponse):
        print('Disconnected from server. Will try to reconnect.')
        await self._connect_channel()

    # async def on_mention(self, notice: NotificationNote):
        # When using this event, if you use MENTION_COMMAND, you must call this method for it to work.
        # await self.progress_command(notice)

    # async def on_note(self, note: Note):
        # print(note.author.username, note.content)

if __name__ == '__main__':
    bot = MyBot()
    asyncio.run(bot.start(
        url=f'{setting.MISSKEY_URL}/streaming'
        , token=setting.MISSKEY_TOKEN
        , debug=True
        , reconnect=True
        ,timeout=1000)
    )
