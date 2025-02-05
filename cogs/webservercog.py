from .modules import pubsub_subscribe
from .modules import setting
from .modules.live_notification import LiveNotification
from datetime import timedelta, timezone
from dateutil.parser import parse
from dateutil.tz import gettz
from discord.ext import tasks
from logging import getLogger
from xml.etree.ElementTree import ParseError
from aiohttp import web
from mipa.ext import commands
from mipa.ext.commands.bot import Bot
from mipa.ext.commands.context import Context

import defusedxml.ElementTree as ET
import datetime, asyncio, copy

LOG = getLogger('webservercog')
LOG.setLevel(setting.LOG_LEVEL)

XML_NAMESPACE = {
    'atom': 'http://www.w3.org/2005/Atom',
    'yt': 'http://www.youtube.com/xml/schemas/2015',
    'media': 'http://search.yahoo.com/mrss/',
}

app = web.Application()
routes = web.RouteTableDef()

# コグとして用いるクラスを定義。
class WebServerCog(commands.Cog):
    # WebServerCogクラスのコンストラクタ。Botを受取り、インスタンス変数として保持。
    def __init__(self, bot):
        self.bot = bot
        self.liveNotification = LiveNotification(bot)
        self.JST = timezone(timedelta(hours=+9), 'JST')
        self.FILTERWORD_MAX_SIZE = 1500
        self.task_is_excuting = False
        self.noticeList = []
        # self.web_server.start()
        # FALSEの場合、最初はsubscribeしない
        self.first = setting.PUBSUB_SUBSCRIBE_EXECUTE_FIRST
        self.first_execute = True

        # ref.https://stackoverflow.com/questions/48693069/running-flask-a-discord-bot-in-the-same-application
        @routes.get('/handler')
        async def get(request):
            try:
                # LOG.debug(request)
                LOG.debug(request.query)
                data = '200'
                request_hub_mode = request.query.get('hub.mode', '')
                if request_hub_mode == 'unsubscribe' \
                or request_hub_mode == 'subscribe':
                    data = request.query.get('hub.challenge', '')
                    LOG.debug(data)
                else:
                    LOG.debug('Not (un)!subscribe')
                return web.Response(text=data)
            except Exception as e:
                LOG.debug(str(e))
                return web.Response(text='OK')

        @routes.post('/handler')
        async def post(request):
            try:
                LOG.debug(request)
                binary = await request.read()
                text = binary.decode(encoding='utf-8')
                LOG.debug(text)
                try :
                    root = ET.fromstring(text)
                    for entry in root.iter('{'+XML_NAMESPACE['atom']+'}entry'):
                        if entry is None:
                            continue
                        # TODO:確認するため出力
                        LOG.info('********************* element *********************')
                        # author = entry.find('atom:author', XML_NAMESPACE)
                        videoId=entry.find('yt:videoId', XML_NAMESPACE).text
                        channelId=entry.find('yt:channelId', XML_NAMESPACE).text
                        title=entry.find('atom:title', XML_NAMESPACE).text
                        link=entry.find('atom:link', XML_NAMESPACE).get('href')
                        # authorName=author.find('atom:name', XML_NAMESPACE).text
                        # authorUri=author.find('atom:uri', XML_NAMESPACE).text
                        published=parse(entry.find('atom:published', XML_NAMESPACE).text).astimezone(gettz('Asia/Tokyo'))
                        updated=parse(entry.find('atom:updated', XML_NAMESPACE).text).astimezone(gettz('Asia/Tokyo'))
                        group = entry.find('media:group', XML_NAMESPACE)
                        thumbnail = ''
                        description = ''
                        if group:
                            thumbnail=group.find('media:thumbnail', XML_NAMESPACE).get('url')
                            description=group.find('media:description', XML_NAMESPACE).text
                            LOG.debug(f'thumbnail:{thumbnail}')
                            LOG.debug(f'description:{description}')
                        LOG.info(f'videoId:{videoId} from channelId:{channelId}')
                        LOG.info(f'title: {title} / link: {link}')
                        LOG.info(f'published: {published} / updated: {updated}')
                        LOG.info('********************* end *********************')
                        # DBチェック(&更新処理), 予約でない(ライブ配信開始or動画の)場合、通知
                        list = await self.liveNotification.get_youtube(channelId, videoId, updated)
                        if list:
                            self.noticeList.extend(list)
                            LOG.debug(self.noticeList)
                            LOG.debug('********************* start check_and_send!!!!! *********************')
                            try:
                                # await self.check_and_send()
                                loop = asyncio.get_event_loop()
                                task = loop.create_task(self.check_and_send())
                            except Exception as e:
                                LOG.error(str(e))
                                return
                            LOG.debug('********************* end check_and_send!!!!! *********************')
                except ParseError as e:
                    LOG.error('ParseError:' + str(e))
                    return
                return
            except Exception as e:
                LOG.error(str(e))
                return

        self.webserver_port = setting.PORT
        LOG.info('first:' + str(self.first))
        LOG.info('port:'+ str(self.webserver_port))
        app.add_routes(routes)
        self.on_ready.start()

    # 読み込まれた時の処理
    @tasks.loop(name='on_ready', count=1)
    async def on_ready(self):
        LOG.info("webservercog on_ready start")
        await self.web_server()
        # self.web_server.start()
        await asyncio.sleep(1)
        await self.liveNotification.prepare()  # db準備
        # 動いておらず、起動フラグがTrue(または指定なし)の場合、PubSub登録を実行
        if not self.day_printer.is_running() and self.first and self.first_execute:
            await self.day_printer.start()
            LOG.info("day_printer start")
            self.first_execute = False # 次からはon_readyでは実行されない
        else:
            LOG.info("day_printer not start")

    def cog_unload(self):
        self.printer.cancel()

    # TODO:1日1回PubSub登録(&3日?すぎた未済リザーブの整理&180日?すぎたリザーブの整理)
    #@tasks.loop(hours=48.0)
    @tasks.loop(hours=24.0)
    async def day_printer(self):
        now_d = datetime.datetime.now(self.JST)
        LOG.info(f'day printer is kicked.({now_d})')
        # 起動フラグがFalseの場合、最初はsubscribeしない(次回から起動)
        if not self.first:
            self.first = True
            return

        subscribe_count = 0
        LOG.info(f'対象数:{str(len(self.liveNotification.live_rows))}')
        for live in self.liveNotification.live_rows:
            if live['type_id'] == self.liveNotification.TYPE_YOUTUBE:
                await pubsub_subscribe.subscribe_by_channel_id(live['channel_id'])
                subscribe_count += 1
                LOG.info(f'実行数:{str(subscribe_count)} (簡易的な)残数:{str(len(self.liveNotification.live_rows)-subscribe_count)}')
                pass
        LOG.info(f'day printer task is finished.')

    async def check_and_send(self):
        # day_printerの確認もしておく
        if not self.day_printer.is_running():
            LOG.info('days_printerが停止してたので起動')
            await self.day_printer.start()
        if len(self.noticeList) == 0:
            LOG.info('len:0.\n no loop')
            return
        else:
            LOG.debug('len:'+str(len(self.noticeList)))
            target_list = copy.deepcopy(self.noticeList)
            self.noticeList = []
            for result_dict in target_list:
                author = result_dict.get('author')
                if author is None or author == '':
                    author = '(不明)'

                # いろいろ取得
                video_title,watch_url,message = self.liveNotification.get_by_result_dict('YouTube', result_dict, author)

                LOG.info(f'{message}\n{watch_url}')
                LOG.info(result_dict)

                channel_id = result_dict.get('channel_id')
                count = 0
                # 対象YouTubeチャンネルをNotificationしている人ごと対応
                for live in self.liveNotification.live_rows:
                    if live['type_id'] == self.liveNotification.TYPE_YOUTUBE:
                        for notification in self.liveNotification.notification_rows:
                            if live['id'] == notification['live_id'] \
                                and channel_id == live['channel_id']:
                                # 説明文短縮処理 & 改行のエスケープをやめる
                                description = self.liveNotification.make_description(result_dict.get('description'), author, 'True')
                                LOG.info(description)

                                # メンション処理
                                mention = ''
                                misskey_user_rows = self.liveNotification.get_misskeyuser_by_notification_id(notification['id'])
                                # user.misskey_host, user.misskey_user_id, user.misskey_username, user.filter_words
                                # (None, '9qx0rhr0ypy00001', 'admin', None)
                                for misskey_user in misskey_user_rows:
                                    # フィルター処理
                                    if misskey_user[3]:
                                        filter_word_list = misskey_user[3].split(',')
                                        filter_continue_flag = False
                                        target_message = video_title+description
                                        for filter_word in filter_word_list:
                                            if filter_word in target_message:
                                                filter_continue_flag = True
                                        if filter_continue_flag:
                                            LOG.info(f'''notification:{notification['id']}, nitification_user_id:{misskey_user[1]}はフィルタで切り捨てられました。\n{watch_url}''')
                                            continue
                                    if misskey_user[0]:
                                        mention += f'''@{misskey_user[2]}@{misskey_user[0]} '''
                                    else:
                                        mention += f'''@{misskey_user[2]} '''

                                message += '\n' + self.liveNotification.make_text_from_dict(description, result_dict)
                                LOG.info(f'''notification:{notification['id']}: started_at:{result_dict.get('started_at','None')}''')

                                count += 1
                                LOG.info(f'''{notification['name']}をCHに通知予定 -> host: {notification['misskey_host']}''')

                                # チャンネルへ書き込み
                                try:
                                    await self.liveNotification.post_misskey(f'{mention} {message}')
                                    LOG.info(f'''{notification['name']}を通知({mention})-> {watch_url}''')
                                except Exception as e:
                                    LOG.error(f'''{notification['name']}でエラーが発生{watch_url}''')
                                    LOG.error(e)
                if count == 0:
                    LOG.info(f'★通知対象者なし -> {message}')
                else:
                    LOG.info(f'★{str(count)}件通知 -> {message}')

    async def web_server(self):
        LOG.info(f'server is start')
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, host='0.0.0.0', port=self.webserver_port)
        await site.start()
        LOG.info(f'server is started(port:{self.webserver_port})')

# Bot本体側からコグを読み込む際に呼び出される関数。
async def setup(bot):
    LOG.info('WebServerCogを読み込む！')
    await bot.add_cog(WebServerCog(bot))  # WebServerCogにBotを渡してインスタンス化し、Botにコグとして登録する。
    LOG.info('WebServerCogおわり')