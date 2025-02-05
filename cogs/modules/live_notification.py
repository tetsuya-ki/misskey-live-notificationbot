import aiohttp
import xml.etree.ElementTree as ET
from datetime import timedelta, timezone
from os.path import join, dirname
from logging import getLogger
from . import setting, pubsub_subscribe
from xml.sax.saxutils import unescape

import datetime,  sqlite3, os, re, json
LOG = getLogger('live-notification')
LOG.setLevel(setting.LOG_LEVEL)

class LiveNotification:
    DATABASE = 'live.db'
    FILE_PATH = join(dirname(__file__), 'files' + os.sep + DATABASE)
    JST = timezone(timedelta(hours=+9), 'JST')
    DATETIME_FORMAT = '%Y/%m/%d(%a) %H:%M:%S'
    DATETIME_FORMAT_TZ = '%Y-%m-%dT%H:%M:%S%z'
    DATETIME_FORMAT_DB = '%Y-%m-%d %H:%M:%S.%f%z'
    LIVE_CONTROL_CHANNEL = 'live_control_channel'
    YOUTUBE = 'YouTube'
    NICOLIVE = 'ニコ生'
    TWITCASTING = 'ツイキャス'
    YOUTUBE_DOMAIN = 'https://www.youtube.com'
    YOUTUBE_URL = f'{YOUTUBE_DOMAIN}/feeds/videos.xml?channel_id='
    YOUTUBE_VIDEO_URL = f'{YOUTUBE_DOMAIN}/watch?v='
    YOUTUBE_URL_FOR_PUBSUB = f'{YOUTUBE_DOMAIN}/xml/feeds/videos.xml?channel_id='
    YOUTUBE_LIVE_URL = f'{YOUTUBE_DOMAIN}/live/'
    TYPE_YOUTUBE = 1
    TYPE_NICOLIVE = 2
    TYPE_TWITCASTING = 3
    NOTIFICATION_MAX = 5
    STATUS_VALID = 'VALID'
    STATUS_INVALID = 'INVALID'
    LIVE_YOUTUBE_STATUS_DELIVERED = 'DELIVERED'
    LIVE_YOUTUBE_STATUS_ERROR = 'ERROR'
    LIVE_YOUTUBE_STATUS_UNDELIVERED = 'UNDELIVERED'
    DESCRIPTION_LENGTH = 1000
    SYSTEM_STATUS_DELETED = 'DELETED'

    def __init__(self, bot):
        self.bot = bot
        self.live_rows = None  # liveの一覧
        self.notification_rows = None  # notificationの結果

    async def prepare(self):
        '''
        sqlite3のdbを準備する

        Parameters
        ----------
        なし

        Returns
        -------
        なし
        '''
        # 何回か使うので...
        create_table_live_youtube_sql = '''
                    CREATE TABLE IF NOT EXISTS live_youtube (
                        channel_id text,
                        video_id text,
                        status text,
                        title text,
                        scheduled_start_time datetime,
                        created_at datetime,
                        updated_at datetime
                    )
                    '''

        conn = sqlite3.connect(self.FILE_PATH)
        with conn:
            cur = conn.cursor()

            create_table_user_sql = '''
                                CREATE TABLE IF NOT EXISTS user (
                                    id integer primary key autoincrement,
                                    misskey_username text,
                                    misskey_host text,
                                    misskey_user_id text,
                                    status text,
                                    filter_words text,
                                    system_status text,
                                    created_at datetime,
                                    updated_at datetime
                                )
                                '''
            create_table_type_sql = '''
                                CREATE TABLE IF NOT EXISTS type (
                                    id integer primary key autoincrement,
                                    name text,
                                    created_at datetime,
                                    updated_at datetime
                                )
                                '''
            create_table_live_sql = '''
                                create table if not exists live (
                                    id integer primary key autoincrement,
                                    type_id integer,
                                    live_user_id integer,
                                    channel_id text,
                                    recent_id text,
                                    recent_movie_length integer,
                                    title text,
                                    created_at datetime,
                                    updated_at datetime
                                )
                                '''
            create_table_notification_sql = '''
                                CREATE TABLE IF NOT EXISTS notification (
                                    id integer primary key autoincrement,
                                    type_id integer,
                                    user_id integer,
                                    live_id integer,
                                    misskey_host text,
                                    created_at datetime,
                                    updated_at datetime
                                )
                                '''
            sql_list = [create_table_user_sql, create_table_type_sql, create_table_live_sql, create_table_notification_sql, create_table_live_youtube_sql]
            for create_table_sql in sql_list:
                cur.execute(create_table_sql)

        # add type
        conn = sqlite3.connect(self.FILE_PATH)
        with conn:
            cur = conn.cursor()
            now = datetime.datetime.now(self.JST)
            insert_sql = 'INSERT INTO type (name,created_at,updated_at) VALUES (?,?,?)'
            check_sql = 'SELECT COUNT(*) FROM type WHERE name = ? '
            cur.execute(check_sql, (self.YOUTUBE,))
            if cur.fetchall()[0][0] == 0:
                remind_param_youtube = (self.YOUTUBE, now, now)
                cur.execute(insert_sql, remind_param_youtube)
                conn.commit()
            cur.execute(check_sql, (self.NICOLIVE,))
            if cur.fetchall()[0][0] == 0:
                remind_param_nicolive = (self.NICOLIVE, now, now)
                cur.execute(insert_sql, remind_param_nicolive)
                conn.commit()
            cur.execute(check_sql, (self.TWITCASTING,))
            if cur.fetchall()[0][0] == 0:
                remind_param_twitcasting = (self.TWITCASTING, now, now)
                cur.execute(insert_sql, remind_param_twitcasting)
                conn.commit()

        self.read()
        LOG.info('準備完了')

    def read(self):
        '''
        ファイルを読み込む(先頭2,000件のみ)

        Parameters
        ----------
        なし

        Returns
        -------
        なし
        '''
        conn = sqlite3.connect(self.FILE_PATH)
        conn.row_factory = sqlite3.Row
        with conn:
            cur = conn.cursor()
            select_notification_sql = '''
                                    select * from notification
                                    inner join type on notification.type_id = type.id
                                    order by notification.id
                                    '''
            LOG.debug(select_notification_sql)
            cur.execute(select_notification_sql)
            self.notification_rows = cur.fetchmany(3000)

            select_live_sql = f'''
                                select * from live
                                where exists (
                                    select 1 from notification
                                    inner join user on notification.user_id = user.id and user.status = 'VALID'
                                    where live.id = notification.live_id
                                )
                                order by live.id
                                '''
            LOG.debug(select_live_sql)
            cur.execute(select_live_sql)
            self.live_rows = cur.fetchmany(2000)
            LOG.debug(self.live_rows)

            LOG.info('＊＊＊＊＊＊読み込みが完了しました＊＊＊＊＊＊')

    def get_user(self, conn, misskey_host, misskey_user_id, misskey_username=None):
        '''
        Misskeyのuser_idをもとに、live notificationのuser_idを取得

        Parameters
        ----------
        conn: sqlite3.Connection
            SQLite データベースコネクション
        misskey_host: str
        misskey_user_id: str
            Misskeyのuser_id
        misskey_username: str
            Misskeyのusername

        Returns
        -------
        user_id: str
            live notification userのid
        '''
        if misskey_host is None:
            select_user_sql = 'SELECT id FROM user WHERE misskey_host is NULL and misskey_user_id = ?'
            select_user_param = (misskey_user_id,)
        else:
            select_user_sql = 'SELECT id FROM user WHERE misskey_host = ? and misskey_user_id = ?'
            select_user_param = (misskey_host, misskey_user_id,)
        with conn:
            cur = conn.cursor()
            cur.execute(select_user_sql, select_user_param)
            fetch = cur.fetchone()
            user_id = fetch[0] if fetch is not None else None
            if user_id is None:
                now = datetime.datetime.now(self.JST)
                create_user_sql = 'INSERT INTO user (misskey_username, misskey_host, misskey_user_id, status, created_at, updated_at) VALUES (?,?,?,?,?,?)'
                user_param = (misskey_username, misskey_host, misskey_user_id, self.STATUS_VALID, now, now)
                conn.execute(create_user_sql, user_param)
                # get id
                get_id_sql = 'SELECT id FROM user WHERE rowid = last_insert_rowid()'
                cur.execute(get_id_sql)
                user_id = cur.fetchone()[0]
                LOG.debug(f'userにid:{id}({user_id})を追加しました')
                conn.commit()
            return user_id

    def get_user_filterword(self, conn, misskey_host, misskey_user_id):
        '''
        フィルターワードを取得

        Parameters
        ----------
        conn: sqlite3.Connection
            SQLite データベースコネクション
        misskey_host: str
        misskey_user_id: str
            Misskeyのuser_id

        Returns
        -------
        filter_words: str
            フィルターワード

        '''
        if misskey_host is None:
            select_user_filterword_sql = 'SELECT filter_words FROM user WHERE misskey_host is Null and misskey_user_id = ?'
            param = (misskey_user_id,)
        else:
            select_user_filterword_sql = 'SELECT filter_words FROM user WHERE misskey_host = ? and misskey_user_id = ?'
            param = (misskey_host, misskey_user_id,)

        with conn:
            cur = conn.cursor()
            cur.execute(select_user_filterword_sql, param)
            fetch = cur.fetchone()
            if fetch is not None and len(fetch) > 0 and fetch[0] is not None:
                return list(fetch)
            else:
                return ''

    def get_channel_id(self, conn, channel_id:str):
        '''
        channel_idをもとに、live notification idとtype_idを取得

        Parameters
        ----------
        conn: sqlite3.Connection
            SQLite データベースコネクション
        channel_id: str
            channel_id(YouTubeのchannel_idやニコニコ動画のコミュニティID)

        Returns
        -------
        id: int
            live notificationのid
        type_id: int
            対象のtype_id
        '''
        # 存在をチェック(あるならlive.idを返却)
        select_live_sql = 'SELECT id,type_id FROM live WHERE channel_id=:channel_id'
        with conn:
            cur = conn.cursor()
            list = [channel_id]
            list.append(channel_id.replace('co', ''))
            for channel in list:
                cur.execute(select_live_sql, {'channel_id':channel})
                result = cur.fetchall()
                LOG.debug(result)
                if len(result) != 0:
                    return result[0]
            else:
                return None,None

    def get_channel_name(self, conn, channel_id:str):
        '''
        channel_idをもとに、live notification titleとtype_nameを取得

        Parameters
        ----------
        conn: sqlite3.Connection
            SQLite データベースコネクション
        channel_id: str
            channel_id(YouTubeのchannel_idやニコニコ動画のコミュニティID)

        Returns
        -------
        title: str
            チャンネル名称
        name: str
            type_name(YouTubeやニコ生等)
        '''
        # 存在をチェック(あるならlive.title,type.nameを返却)
        select_live_sql = 'SELECT live.title,type.name FROM live INNER JOIN type on type.id = live.type_id WHERE channel_id=:channel_id'
        with conn:
            cur = conn.cursor()
            list = [channel_id]
            list.append(channel_id.replace('co', ''))
            for channel in list:
                cur.execute(select_live_sql, {'channel_id':channel})
                result = cur.fetchall()
                LOG.debug(result)
                if len(result) != 0:
                    return result[0]
            else:
                return None,None

    def get_live_youtube(self, channel_id:str):
        '''
        channel_idをもとに、live_youtubeを取得

        Parameters
        ----------
        channel_id: str
            channel_id(YouTubeのchannel_id)

        Returns
        -------
        live_youtube: live_youtube
            live_youtube
        '''
        conn = sqlite3.connect(self.FILE_PATH)
        with conn:
            now = datetime.datetime.now(self.JST)
            overdue_date = now + datetime.timedelta(days=-setting.OVERDUE_DATE_NUM)
            overdue_date_ut = overdue_date.timestamp()
            future_date = now + datetime.timedelta(hours=1)
            future_date_ut = future_date.timestamp()

            # 存在をチェック
            select_live_youtube_sql = 'SELECT * FROM live_youtube WHERE channel_id=:channel_id AND scheduled_start_time>=:overdue_date AND scheduled_start_time<=:future_date AND status=:status'
            cur = conn.cursor()
            cur.execute(select_live_youtube_sql, {'channel_id':channel_id, 'overdue_date':overdue_date_ut, 'future_date':future_date_ut, 'status':self.LIVE_YOUTUBE_STATUS_UNDELIVERED})
            result = cur.fetchall()

        if len(result) != 0:
            LOG.info(result)
            return result
        else:
            return None

    def select_live_youtube(self, channel_id:str, video_id:str):
        '''
        channel_id,video_idをもとに、live_youtubeを取得

        Parameters
        ----------
        channel_id: str
            channel_id(YouTubeのchannel_id)
        video_id: str
            video_id(YouTubeのvideo_id)

        Returns
        -------
        live_youtube: live_youtube
            live_youtube
        '''
        conn = sqlite3.connect(self.FILE_PATH)
        with conn:
            # 存在をチェック
            select_live_youtube_sql = 'SELECT * FROM live_youtube WHERE channel_id=:channel_id AND video_id=:video_id'
            cur = conn.cursor()
            cur.execute(select_live_youtube_sql, {'channel_id':channel_id, 'video_id':video_id})
            result = cur.fetchall()
            LOG.debug(result)
        if len(result) != 0:
            return result[0]
        else:
            return None

    async def set_youtube(self, conn, channel_id:str):
        '''
        YouTubeをセットします

        Parameters
        ----------
        conn: sqlite3.Connection
            SQLite データベースコネクション
        channel_id: str
            YouTubeのchannel_id

        Returns
        -------
        live_id: int
            登録したlive notificationのid
        type_id: int
            登録したlive notificationのtype_id(YouTubeのため、「1」)
        '''
        # xmlを確認
        async with aiohttp.ClientSession() as session:
            async with session.get(self.YOUTUBE_URL+channel_id) as r:
                if r.status == 200:
                    response = ET.fromstring(await r.text())
                    title = response[3].text if len(response) > 3 and response[3] is not None else None
                    recent_id = response[7][1].text if len(response) > 7 and response[7] is not None else None
                    youtube_recent_url = response[7][4].attrib['href'] if len(response) > 7 and response[7][4] is not None else ''
                else:
                    return None,None
        # データ登録
        with conn:
            cur = conn.cursor()
            now = datetime.datetime.now(self.JST)
            # pytubeでYouTube Objectを作成し、動画の長さを取得(長さが0なら未配信とみなす)
            youtube_recent_length = 0
            try:
                #youtube_recent_length = YouTube(youtube_recent_url).length
                youtube_recent_length = await self.get_youtube_length_mysef(youtube_recent_url)
            except:
                pass

            create_live_sql = 'INSERT INTO live (type_id, live_user_id, channel_id, recent_id, recent_movie_length, title, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?)'
            live_param = (self.TYPE_YOUTUBE, None, channel_id, recent_id, youtube_recent_length, title, now, now)
            cur.execute(create_live_sql, live_param)
            # subscribe
            await pubsub_subscribe.subscribe(channel_id)
            # get id
            get_id_sql = 'SELECT id FROM live WHERE rowid = last_insert_rowid()'
            cur.execute(get_id_sql)
            live_id = cur.fetchone()[0]
            LOG.info(f'liveにid:{live_id}({channel_id})を追加しました')
            conn.commit()
            return live_id,self.TYPE_YOUTUBE

    async def get_youtube(self, channel_id:str, video_id:str, updated:int=None, db_flg:bool=False):
        '''
        YouTubeを確認します(予約リストを確認し、開始されているものを通知対象として返却します)

        Parameters
        ----------
        channel_id: str
            YouTubeのchannel_id
        video_id: str
            YouTubeのvideo_id
        updated: int
            updated
        db_flg: bool
            DBからアクセスしているか否か(デフォルトはFalse)

        Returns
        -------
        response_list: list(dict)
            以下のdictを持つリスト
                title: タイトル
                description: 説明文
                watch_url: 動画のURL
                started_at: 動画の開始日時
                thumbnail: 動画のサムネイル画像
        '''
        LOG.info(f'process start->video_id:{video_id}.')
        updated_at = None
        if updated is not None:
            updated_at = updated.strftime(self.DATETIME_FORMAT)
        if not db_flg:
            result = self.select_live_youtube(channel_id, video_id)
            # 存在しない場合は、新規の情報がきた扱いとする
            if not result:
                LOG.info(f'<pubsub>channel_id:{channel_id}, video_id:{video_id}')
            else:
                # DBに存在し、DBのほうが新しい場合は無視
                LOG.debug(f'''pubsub:{updated.strftime(self.DATETIME_FORMAT)}''')
                db_updated_datetime = datetime.datetime.strptime(result[-1], self.DATETIME_FORMAT_DB)
                LOG.debug(f'''DB    :{db_updated_datetime.strftime(self.DATETIME_FORMAT)}''')
                # 1分以内は誤差と考える
                db_updated_datetime = db_updated_datetime + timedelta(minutes=1)
                if updated is not None and updated <= db_updated_datetime:
                    LOG.info(f'DBのほうが新しいため却下:{video_id} ->{db_updated_datetime.strftime(self.DATETIME_FORMAT)}')
                    return
                # 配信済となっている場合は無視
                if result[2] == self.LIVE_YOUTUBE_STATUS_DELIVERED:
                    LOG.info(f'DBが配信済扱いのため却下:{video_id} ->{result[3]}')
                    return
        # xmlを確認
        response_list = await self.get_youtube_and_write(channel_id, video_id, updated_at)
        return response_list

    async def get_youtube_and_write(self, channel_id:str, video_id:str, updated_at_by_page:str=''):
        # 動画が追加されたか、前回確認時に動画の長さが0だった場合のみ、pytubeでYouTube Objectを作成し、動画の長さを取得(長さが0なら未配信とみなす)
        LOG.info(f'process start->video_id:{video_id}.')
        youtube_url = self.get_youtube_url(video_id)

        # 初期化
        liveStartTime,title,lengthSeconds,publish_datetime_str,live_streaming_start_datetime,live_streaming_start_jst,live_streaming_end_datetime = None,None,None,None,None,None,None
        description,author = '',''
        isLiveNow,isMembersOnly = False,False

        # 実際にアクセスしてみて、動画情報を取得
        # TODO:後で消す
        LOG.info(f'aiohttp.ClientSession_start:{video_id}.')
        async with aiohttp.ClientSession() as session:
            headers={"accept-language": "ja-JP"}
            async with session.get(youtube_url, headers=headers) as r:
                if r.status == 200:
                    # TODO:後で消す
                    LOG.info(f'aiohttp.ClientSession_end:{video_id}.')
                    html_raw = await r.text()
                    html = html_raw.replace('\u3000','  ').replace('\u200d',' ').replace('\u200D',' ').replace('\\u0026','&')
                    if html_raw != html:
                        LOG.info('html変換実施')
                    # title
                    match_object = re.search(r'"title":{"simpleText":"(.+?)"}', html)
                    if match_object is not None and len(match_object.groups()) >= 1:
                        title = match_object.group(1)
                        LOG.debug(f'title:{title}')
                    # author
                    match_object = re.search(r'"viewCount":"\d+?","author":"(.+?)",', html)
                    if match_object is not None and len(match_object.groups()) >= 1:
                        author = match_object.group(1)
                        LOG.debug(f'author:{author}')
                    # scheduledStartTime startTimestamp":"2023-11-19T05:17:18+00:00"},
                    match_object = re.search(r'"liveStreamOfflineSlateRenderer":{"scheduledStartTime":"(\d+)"', html)
                    match_object2 = re.search(r'"startTimestamp":"(.+?)"\}?,', html)
                    if match_object is not None and len(match_object.groups()) >= 1:
                        liveStartTime = int(match_object.group(1))
                        dt = datetime.datetime.fromtimestamp(liveStartTime)
                        live_streaming_start_jst = dt.astimezone(self.JST)
                        live_streaming_start_datetime = dt.strftime(self.DATETIME_FORMAT)
                        LOG.debug(f'live_streaming_start_datetime:{live_streaming_start_datetime}')
                    elif match_object2 is not None and len(match_object2.groups()) >= 1:
                        liveStartTime_mo = match_object2.group(1)
                        live_streaming_start = datetime.datetime.strptime(liveStartTime_mo, self.DATETIME_FORMAT_TZ)
                        live_streaming_start_jst = live_streaming_start.astimezone(self.JST)
                        liveStartTime = int(live_streaming_start_jst.timestamp())
                        live_streaming_start_datetime = live_streaming_start_jst.strftime(self.DATETIME_FORMAT)
                        LOG.debug(f'live_streaming_start_datetime:{live_streaming_start_datetime}')
                    # thumbnail
                    match_object = re.search(r'"thumbnail":{"thumbnails":\[{"url":"(.+?)",', html)
                    if match_object is not None and len(match_object.groups()) >= 1:
                        thumbnail = match_object.group(1)
                        LOG.debug(f'thumbnail:{thumbnail}')
                    match_object = re.search(r'"thumbnail":{"thumbnails":\[.+{"url":"(.+?)","width":1920,"height":1080}\]', html)
                    if match_object is not None and len(match_object.groups()) >= 1:
                        thumbnail = match_object.group(1)
                        LOG.debug(f'thumbnail:{thumbnail}')
                    # lengthSeconds
                    match_object = re.search(r'"},"lengthSeconds":"(.+?)",', html)
                    if match_object is not None and len(match_object.groups()) >= 1:
                        lengthSecondsStr = match_object.group(1)
                        lengthSeconds = int(lengthSecondsStr) if type(lengthSecondsStr) is str else lengthSecondsStr
                        LOG.debug(f'lengthSeconds:{lengthSecondsStr}')
                    # description
                    match_object = re.search(r'"shortDescription":"(.*?)",', html)
                    description = "(この動画には説明がありません)"
                    if match_object is not None and len(match_object.groups()) >= 1:
                        if len(match_object.group(1)) > 1:
                            description = self._str_truncate(match_object.group(1), self.DESCRIPTION_LENGTH, '(以下省略)')
                        LOG.info(f'description:{description}')
                    # publishDate
                    match_object = re.search(r'"publishDate":"(.+?)",', html)
                    if match_object is not None and len(match_object.groups()) >= 1:
                        publishDate = match_object.group(1)
                        publish_datetime = datetime.datetime.strptime(publishDate, self.DATETIME_FORMAT_TZ)
                        publish_datetime_jst = publish_datetime.astimezone(self.JST)
                        publish_datetime_str = publish_datetime_jst.strftime(self.DATETIME_FORMAT)
                        LOG.info(f'publishDate:{publish_datetime_str}')
                    # isLiveNow
                    match_object = re.search(r'"isLiveNow":(.+?)\}?,', html)
                    if match_object is not None and len(match_object.groups()) >= 1:
                        isLiveNowStr = match_object.group(1)
                        if isLiveNowStr is not None and type(isLiveNowStr) is str:
                            isLiveNow = True if isLiveNowStr.upper() == 'TRUE' else False
                        LOG.info(f'isLiveNow:{isLiveNowStr}')
                    match_object = re.search(r'"endTimestamp":"(.+?)"\}?,', html)
                    if match_object is not None and len(match_object.groups()) >= 1:
                        striemingEndTime = match_object.group(1)
                        live_streaming_end = datetime.datetime.strptime(striemingEndTime, self.DATETIME_FORMAT_TZ)
                        live_streaming_end_jst = live_streaming_end.astimezone(self.JST)
                        live_streaming_end_datetime = live_streaming_end_jst.strftime(self.DATETIME_FORMAT)
                    # メンバー限定かチェック("iconType":"SPONSORSHIP_STAR")
                    match_object = re.search(r'"iconType":"SPONSORSHIP_STAR"', html)
                    if match_object is not None:
                        isMembersOnly = True
        # TODO:後で消す
        LOG.info(f'htmlを見て色々処理するところ完了:{video_id}.')
        # publishDateが古いものは対象外にする
        now = datetime.datetime.now(self.JST)
        days_1_ago = now - timedelta(days=1)
        if publish_datetime_str:
            if isLiveNow:
                LOG.info(f'ライブ中のためチェック(video_id: {video_id}, 開始時刻:{live_streaming_start_datetime})')
            elif live_streaming_start_jst is not None and live_streaming_start_jst > days_1_ago:
                LOG.info(f'開始時間が最近のためチェック(video_id: {video_id}, 開始時刻:{live_streaming_start_datetime})')
            elif publish_datetime_jst < days_1_ago:
                msg = f'1日以上古いため対応不要(video_id: {video_id}, publishDate:{publish_datetime_str})'
                if live_streaming_start_jst is not None:
                    msg += f', live_streaming_start_jst:{live_streaming_start_jst}'
                LOG.info(msg)
                return
            else:
                # TODO:デバッグ用のため、後で消す
                LOG.info(f'古くない:(video_id: {video_id}, publishDate:{publish_datetime_str})')

        update_flg = False
        # lengthSecondsが0の場合のみ、実際にストリーミングが開始しているか確認
        LOG.debug('length............')
        live_streaming_start_flg = None
        youtube_recent_length = lengthSeconds
        # 画面上でライブ中になっている場合配信中扱い
        if isLiveNow:
            youtube_recent_length = 1
            live_streaming_start_flg = True
            LOG.info(f'ライブ中: {youtube_url}')
            update_flg = True
        # 以下は不要かもしれないが、念の為チェック
        elif youtube_recent_length is not None and (youtube_recent_length == 0 or youtube_recent_length == '0'):
            # TODO:後で消す
            LOG.info(f'念のためチェックのところに来ている:{video_id}.')
            pass
            # try:
            #     LOG.info('youtube_check............')
            #     youtube = YouTube(youtube_url)
            #     youtube_recent_length = youtube.length
            #     if youtube_recent_length == 0:
            #         youtube.streaming_data # 未配信の場合、Errorが発生
            #         youtube_recent_length = 1 # Errorが発生しない場合、1扱いとする
            #         live_streaming_start_flg = True
            #         LOG.info('youtube_check_1')
            #         update_flg = True
            #     else:
            #         update_flg = True
            #         LOG.info('youtube_check_2')
            # except:
            #     LOG.info(f'youtube.streaming_data({video_id}) is None.')
            #     live_streaming_start_flg = False

        NOTIF = None
        try:
            LOG.info(f'DB更新処理開始:{video_id}.')
            # recent_idの更新処理
            conn = sqlite3.connect(self.FILE_PATH)
            LOG.debug('conn')
            with conn:
                cur = conn.cursor()

                # 検索
                select_live_id = 'select updated_at FROM live WHERE recent_id = ?'
                param = (video_id,)
                cur.execute(select_live_id, param)
                row = cur.fetchone()
                updated_at = row[0] if row else None

                select_live_youtube_status = 'select status, scheduled_start_time FROM live_youtube WHERE video_id = ?'
                param = (video_id,)
                cur.execute(select_live_youtube_status, param)
                row = cur.fetchone()
                live_youtube_status = row[0] if row else None
                scheduled_start_time = row[1] if row else None
                # live_youtubeが取得できた場合
                if live_youtube_status is not None:
                    LOG.info(f'live_youtube_status:{live_youtube_status}')
                    # DELIVEREDされており、updateもあれば通知済
                    if updated_at is not None \
                    and live_youtube_status == self.LIVE_YOUTUBE_STATUS_DELIVERED \
                    and scheduled_start_time == liveStartTime:
                        LOG.info(f'通知済: {video_id} -> {updated_at}')
                        return

                # recent_idが違う場合のみ、liveを更新
                now = datetime.datetime.now(self.JST)
                if updated_at is None:
                    # liveの更新
                    update_recent_id_sql = 'UPDATE live SET recent_id = ?, recent_movie_length = ?, updated_at = ? WHERE channel_id = ?'
                    param = (video_id, youtube_recent_length, now, channel_id)
                    cur.execute(update_recent_id_sql, param)
                    # get id
                    get_id_sql = 'SELECT id FROM live WHERE channel_id = ?'
                    cur.execute(get_id_sql, (channel_id,))
                    live_id = cur.fetchone()[0]
                    LOG.info(f'live(id:{live_id}({channel_id}))のrecent_idを{video_id}に更新しました')

                # live_youtubeについて、データがあれば更新、それ以外の場合は登録
                if live_youtube_status is not None:
                    # 開始予定日時変更文言
                    scheduled_time = ''
                    if scheduled_start_time != liveStartTime:
                        scheduled_time = f'(変更あり:{str(scheduled_start_time)} -> {str(liveStartTime)})'
                    elif live_youtube_status == self.LIVE_YOUTUBE_STATUS_UNDELIVERED and not isLiveNow:
                        LOG.info(f'更新不要: {video_id}')
                        return
                    # youtube_liveの更新
                    LOG.debug('!!!!!!youtube_liveの更新!!!!!!')
                    update_recent_id_sql = 'UPDATE live_youtube SET status = ?, scheduled_start_time = ?, updated_at = ? WHERE video_id = ?'
                    if youtube_recent_length and youtube_recent_length > 0:
                        param = (self.LIVE_YOUTUBE_STATUS_DELIVERED, liveStartTime, now, video_id,)
                        LOG.info(f'live_youtube(id:{video_id}({channel_id}))を{self.LIVE_YOUTUBE_STATUS_DELIVERED}に更新しました{scheduled_time}')
                        NOTIF = '更新(開始)'
                    else:
                        param = (self.LIVE_YOUTUBE_STATUS_UNDELIVERED, liveStartTime, now, video_id,)
                        LOG.info(f'live_youtube(id:{video_id}({channel_id}))を{self.LIVE_YOUTUBE_STATUS_UNDELIVERED}に更新しました{scheduled_time}')
                        NOTIF = '更新(何か変更)'
                    cur.execute(update_recent_id_sql, param)
                    conn.commit()
                else:
                    LOG.debug('!!!!!!youtube_liveの追加!!!!!!')
                    insert_live_youtube_sql = 'INSERT INTO live_youtube (channel_id,video_id,status,title,scheduled_start_time,created_at,updated_at) VALUES (?,?,?,?,?,?,?)'
                    if youtube_recent_length and youtube_recent_length > 0 \
                    and (live_streaming_start_jst is None or (live_streaming_start_jst is not None and live_streaming_start_jst <= now)):
                        insert_param = (channel_id, video_id, self.LIVE_YOUTUBE_STATUS_DELIVERED, title, liveStartTime, now, now)
                        NOTIF = '追加(開始)'
                    else:
                        live_streaming_start_flg = False
                        LOG.debug('!!!!!!youtube_liveの追加(0sec)!!!!!!')
                        insert_param = (channel_id, video_id, self.LIVE_YOUTUBE_STATUS_UNDELIVERED, title, liveStartTime, now, now)
                        NOTIF = '追加(予約)'
                    cur.execute(insert_live_youtube_sql, insert_param)
                    conn.commit()
        finally:
            # 更新が発生していた場合のみ、再読み込み
            if NOTIF:
                self.read()
            LOG.debug('!!!!!!db end!!!!!!')

        # 定期更新処理の場合(その場合、updated_atがNone)、ライブ再生開始じゃない場合は無視
        if updated_at_by_page is None and not update_flg:
            LOG.info('定期更新処理の場合、ライブ開始ではないパターンは通知なし')
            return
        LOG.debug('!!!!!!return!!!!!!')
        # update_atをうめる
        if updated_at_by_page is None:
            if live_streaming_end_datetime is not None:
                updated_at_by_page = live_streaming_end_datetime
            elif live_streaming_start_datetime is not None:
                updated_at_by_page = live_streaming_start_datetime
            else:
                updated_at_by_page = publish_datetime_str
        LOG.info(f'{video_id}は何かしら通知されるはず！ -> {NOTIF}')
        return [{
            'title': title
            ,'description': description
            ,'watch_url': youtube_url
            ,'started_at': live_streaming_start_datetime
            ,'thumbnail': thumbnail
            ,'live_streaming_start_flg': live_streaming_start_flg
            ,'channel_id': channel_id
            ,'author': author
            ,'updated_at': updated_at_by_page
            ,'lengthSeconds': lengthSeconds
            ,'isMembersOnly': isMembersOnly
            }]

    def get_youtube_url(self, video_id):
        return self.YOUTUBE_VIDEO_URL + video_id

    async def set_nicolive(self, conn, channel_id:str):
        '''
        ニコ生をセットします

        Parameters
        ----------
        conn: sqlite3.Connection
            SQLite データベースコネクション
        channel_id: str
            ニコ生のchannel_id

        Returns
        -------
        live_id: int
            登録したlive notificationのid
        type_id: int
            登録したlive notificationのtype_id(ニコ生のため、「2」)
        '''
        channel_id = channel_id.replace('co', '')
        nico_communities_url = f'https://com.nicovideo.jp/api/v1/communities/{channel_id}/lives.json?limit=1&offset=0'
        try:
            async with aiohttp.ClientSession() as session:
                async with session.get(nico_communities_url) as r:
                    if r.status == 200:
                        nico_communities_response = await r.json()
                        nico_user_id = str(nico_communities_response['data']['lives'][0]['user_id'])
                        nico_recent_id = str(nico_communities_response['data']['lives'][0]['id'])
                    else:
                        return None,None
            # get user
            nico_user_url = f'https://account.nicovideo.jp/api/public/v1/users/{nico_user_id}.json'
            async with aiohttp.ClientSession() as session:
                async with session.get(nico_user_url) as r:
                    if r.status == 200:
                        nico_user_response = await r.json()
                        nico_nickname = nico_user_response['data']['nickname']
                    else:
                        return None,None
        except:
            LOG.error('ニコニコでなんらかのエラーが発生したので無視します')
            return None,None
        # データ登録
        with conn:
            cur = conn.cursor()
            now = datetime.datetime.now(self.JST)
            create_live_sql = 'INSERT INTO live (type_id, live_user_id, channel_id, recent_id, title, created_at, updated_at) VALUES (?,?,?,?,?,?,?)'
            live_param = (self.TYPE_NICOLIVE, int(nico_user_id), channel_id, nico_recent_id, nico_nickname, now, now)
            cur.execute(create_live_sql, live_param)
            # get id
            get_id_sql = 'SELECT id FROM live WHERE rowid = last_insert_rowid()'
            cur.execute(get_id_sql)
            live_id = cur.fetchone()[0]
            LOG.info(f'liveにid:{id}({channel_id})を追加しました')
            conn.commit()
            return live_id,self.TYPE_NICOLIVE

    async def get_nicolive(self, channel_id:str, recent_id:str):
        '''
        ニコ生を確認します(放送中の場合、recent_idに登録し、通知対象を返却します)

        Parameters
        ----------
        channel_id: str
            ニコ生のchannel_id
        recent_id: str
            最新の動画ID

        Returns
        -------
        response_list: list(dict)
            以下のdictを持つリスト
                title: タイトル
                description: 説明文(前の説明と同じ場合省略される)
                watch_url: 動画のURL
                started_at: 動画の開始日時
                recent_id: 最新の動画ID
        '''
        # json
        nico_live_url = f'https://com.nicovideo.jp/api/v1/communities/{channel_id}/lives/onair.json'
        try:
            async with aiohttp.ClientSession() as session:
                async with session.get(nico_live_url) as r:
                    if r.status == 200:
                        nico_live_response = await r.json()
                        nico_live_status = nico_live_response['meta']['status']
                        LOG.debug(nico_live_status)
                        # 放送中かチェック
                        if nico_live_status != 200:
                            return
                        nico_live_id = nico_live_response['data']['live']['id']
                        # すでに通知済かチェック
                        if recent_id == nico_live_id:
                            return

                        # recent_idの更新処理
                        conn = sqlite3.connect(self.FILE_PATH)
                        with conn:
                            cur = conn.cursor()
                            now = datetime.datetime.now(self.JST)
                            update_recent_id_sql = 'UPDATE live SET recent_id = ?, updated_at = ? WHERE channel_id = ?'
                            param = (nico_live_id, now, channel_id)
                            cur.execute(update_recent_id_sql, param)
                            # get id
                            get_id_sql = 'SELECT id FROM live WHERE channel_id = ?'
                            cur.execute(get_id_sql, (channel_id,))
                            live_id = cur.fetchone()[0]
                            LOG.info(f'liveにid:{live_id}({channel_id})のrecent_idを{nico_live_id}に更新しました')
                        conn.commit()
                        self.read()

                        # ニコ生は地味にISOフォーマットではないので変換する(replace('+0900','+09:00'))
                        nico_started_at = nico_live_response['data']['live']['started_at'].replace('+0900','+09:00')
                        dt_started_jst = datetime.datetime.fromisoformat(nico_started_at)
                        dt_jst_text = dt_started_jst.strftime(self.DATETIME_FORMAT)

                        # 説明文の文字数削減
                        description = self._str_truncate(nico_live_response['data']['live']['description'], self.DESCRIPTION_LENGTH, '(以下省略)')

                        # 通知対象として返却
                        return [{'title': str(nico_live_response['data']['live']['title'])
                                ,'description': str(description)
                                ,'watch_url': str(nico_live_response['data']['live']['watch_url'])
                                ,'started_at': dt_jst_text
                                ,'recent_id': nico_live_id
                                }]
        except:
            LOG.error('ニコニコでなんらかのエラーが発生したので無視')
            return

    async def set_twitcasting(self, conn, channel_id:str):
        '''
        ツイキャスをセットします

        Parameters
        ----------
        conn: sqlite3.Connection
            SQLite データベースコネクション
        channel_id: str
            ツイキャスのchannel_id

        Returns
        -------
        live_id: int
            登録したlive notificationのid
        type_id: int
            登録したlive notificationのtype_id(ツイキャスのため、「3」)
        '''
        nickname = channel_id
        # 最新の動画IDをリクエスト。存在する場合はユーザーページを開き、投稿者名を取得
        twicas_user_url = f'https://twitcasting.tv/{channel_id}'
        async with aiohttp.ClientSession() as session:
            async with session.get(twicas_user_url) as r:
                if r.status == 200:
                    html = await r.text()
                    match_object = re.search(r'<span class="tw-user-nav-name">(.+?)\s*</span>', html)
                    if match_object is not None and len(match_object.groups()) >= 1:
                        nickname = unescape(match_object.group(1))
                else:
                    return None,None
        # データ登録
        with conn:
            cur = conn.cursor()
            now = datetime.datetime.now(self.JST)
            create_live_sql = 'INSERT INTO live (type_id, live_user_id, channel_id, recent_id, title, created_at, updated_at) VALUES (?,?,?,?,?,?,?)'
            live_param = (self.TYPE_TWITCASTING, None, channel_id, None, nickname, now, now)
            cur.execute(create_live_sql, live_param)
            # get id
            get_id_sql = 'SELECT id FROM live WHERE rowid = last_insert_rowid()'
            cur.execute(get_id_sql)
            live_id = cur.fetchone()[0]
            LOG.info(f'liveにid:{id}({channel_id})を追加しました')
            conn.commit()
            return live_id,self.TYPE_TWITCASTING

    async def get_twitcasting(self, channel_id:str, recent_id:str=None):
        '''
        ツイキャスを確認します(放送中の場合、recent_idに登録し、通知対象を返却します)

        Parameters
        ----------
        channel_id: str
            ツイキャスのchannel_id
        recent_id: str
            最新の動画ID

        Returns
        -------
        response_list: list(dict)
            以下のdictを持つリスト
                title: タイトル
                description: 説明文
                watch_url: 動画のURL
                started_at: 動画の開始日時
                thumbnail: 動画のサムネイル画像(あれば)
                recent_id: 最新の動画ID
        '''
        # json
        twicas_islive = f'https://twitcasting.tv/userajax.php?c=islive&u={channel_id}'
        async with aiohttp.ClientSession() as session:
            async with session.get(twicas_islive) as r:
                if r.status == 200:
                    resp = await r.text()
                    # 放送中かチェック(レスポンスが0以外のときは放送中)
                    if resp is not None and resp != '0':
                        twicas_islive_response = json.loads(resp)
                        twicas_live_movie = twicas_islive_response.get('url')
                        LOG.debug(channel_id + '-> ' + str(twicas_live_movie))
                        twicas_latest_movie_id = twicas_live_movie.split('/')[-1]
                        # すでに通知済かチェック
                        if recent_id is not None and recent_id == str(twicas_latest_movie_id):
                            return

                        # recent_idの更新処理
                        conn = sqlite3.connect(self.FILE_PATH)
                        with conn:
                            cur = conn.cursor()
                            now = datetime.datetime.now(self.JST)
                            update_recent_id_sql = 'UPDATE live SET recent_id = ?, updated_at = ? WHERE channel_id = ?'
                            param = (twicas_latest_movie_id, now, channel_id)
                            cur.execute(update_recent_id_sql, param)
                            # get id
                            get_id_sql = 'SELECT id FROM live WHERE channel_id = ?'
                            cur.execute(get_id_sql, (channel_id,))
                            live_id = cur.fetchone()[0]
                            LOG.info(f'liveにid:{live_id}({channel_id})のrecent_idを{twicas_latest_movie_id}に更新しました')
                        conn.commit()
                        self.read()

                        temp_description = ''
                        # ユーザーページを開き、タイトル、説明文を取得
                        twicas_user_url = f'https://twitcasting.tv/{channel_id}'
                        async with aiohttp.ClientSession() as session:
                            async with session.get(twicas_user_url) as r:
                                if r.status == 200:
                                    html = await r.text()
                                    # 配信名, 説明文, 時間, サムネイル
                                    match_object_title = re.search(r'<meta property="og:title" content="(.*)"/?>', html)
                                    if match_object_title is not None and len(match_object_title.groups()) >= 1:
                                        title = unescape(match_object_title.group(1))
                                    match_object_description = re.search(r'<meta name="description"\n?\s*content="(.*)"/?>', html)
                                    if match_object_description is not None and len(match_object_description.groups()) >= 1:
                                        temp_description = unescape(match_object_description.group(1))
                                        temp_description = re.sub(title+r'\s*/\s*', '', temp_description)
                                    dt_jst_text = '不明'
                                    match_object_startedAt = re.search(r'data-started-at="(\d+)"', html)
                                    if match_object_startedAt is not None and len(match_object_startedAt.groups()) >= 1:
                                        temp_startedAt = match_object_startedAt.group(1)
                                        if temp_startedAt is not None and temp_startedAt.isdigit():
                                            int_startedAt = int(temp_startedAt.removesuffix('000'))
                                            started_datetime = datetime.datetime.fromtimestamp(int_startedAt, self.JST)
                                            dt_jst_text = started_datetime.strftime(self.DATETIME_FORMAT)
                                    match_object_image = re.search(r'<meta property="og:image" content="(.*)"/?>', html)
                                    if match_object_image is not None and len(match_object_image.groups()) >= 1:
                                        temp_image = match_object_image.group(1)
                                else:
                                    return
                    else:
                        return

                    # 説明文の組み立て
                    description = self._str_truncate(temp_description, self.DESCRIPTION_LENGTH, '(以下省略)')

                    twicas_url = f'https://twitcasting.tv/{channel_id}/movie/{twicas_latest_movie_id}'
                    twicas_dict = {'title': title
                                    ,'description': str(description)
                                    ,'watch_url': twicas_url
                                    ,'started_at': dt_jst_text
                                    ,'recent_id': str(twicas_latest_movie_id)}
                    if temp_image:
                        twicas_dict['thumbnail'] = temp_image

                    # 通知対象として返却
                    return [twicas_dict]

    def set_notification(self, conn, type_id:int, user_id:str, live_id:int, misskey_host:str, channel_id:str):
        '''
        ((直接使わない想定)通知をセットします(すでに登録された通知の場合、登録しません)

        Parameters
        ----------
        conn: sqlite3.Connection
            SQLite データベースコネクション
        type_id: int
            live notificationのtype_id
        user_id: str
            live notificationのuser_id
        live_id: int
            live notificationのlive_id
        misskey_host: str
        channel_id: str
            登録するchannel_id

        Returns
        -------
        message: str
            登録した配信通知についてのメッセージ
        '''
        LOG.debug('set_notification: ' + channel_id)
        # notificationを検索(live_id+user_id+hostがあれば処理終了)
        where_notification_host = 'misskey_host=:misskey_host'
        select_notification_sql = f'SELECT id FROM notification WHERE user_id=:user_id and live_id=:live_id and {where_notification_host}'
        with conn:
            cur = conn.cursor()
            param = {'user_id':user_id, 'live_id':live_id, 'misskey_host':misskey_host}
            cur.execute(select_notification_sql, param)
            fetch = cur.fetchone()
            notification_id = fetch[0] if fetch is not None else None
            if notification_id is not None:
                message = f'すでに通知対象として登録済みです(notificaiton_id: {str(notification_id)})'
                LOG.debug(message)
                return message
            else:
                now = datetime.datetime.now(self.JST)
                create_notificationsql = 'INSERT INTO notification (type_id, user_id, live_id, misskey_host, created_at, updated_at) VALUES (?,?,?,?,?,?)'
                notification_param = (type_id, user_id, live_id, misskey_host, now, now)
                cur.execute(create_notificationsql, notification_param)
                # get id
                get_id_sql = 'SELECT id FROM notification WHERE rowid = last_insert_rowid()'
                cur.execute(get_id_sql)
                id = cur.fetchone()[0]
                live_title,type_name = self.get_channel_name(conn, channel_id)
                message = f'notificationにid:{id}を追加しました({live_title}({type_name})のこと)'
                LOG.debug(message)
                conn.commit()
            return message

    async def register_live_notification(self, misskey_host: str, misskey_username:str, misskey_user_id:str, channel_id:str):
        '''
        配信通知を登録

        Parameters
        ----------
        misskey_host: str
        username: str
            Misskeyのusername
        misskey_user_id: str
            Misskeyのuser_id
        channel_id: str
            登録するchannel_id

        Returns
        ----------
        message: str
            登録した通知についてのメッセージ
        '''
        conn = sqlite3.connect(self.FILE_PATH)
        with conn:
            user_id = self.get_user(conn, misskey_host, misskey_user_id, misskey_username)
            live_id,type_id = self.get_channel_id(conn, channel_id)
            if live_id is None:
                # YouTube @xxxxの変換、その後、チャンネル確認
                match_object = re.search(r'https://www.youtube.com/@(.+)$', channel_id)
                if match_object is not None and len(match_object.groups()) >= 1:
                    LOG.debug(f'変換前->channel_id: {channel_id}')
                    async with aiohttp.ClientSession() as session:
                        headers={"accept-language": "ja-JP"}
                        async with session.get(match_object.group(0), headers=headers) as r:
                            if r.status == 200:
                                html = await r.text()
                                match_object2 = re.search(r'"channelUrl":"(https://www.youtube.com/channel/.+?)"', html)
                                if match_object2 is not None and len(match_object2.groups()) >= 1:
                                    channel_id = match_object2.group(1)
                                    LOG.debug(f'変換後->channel_id: {channel_id}')
                match_object = re.search(r'https://www.youtube.com/channel/(.+)$', channel_id)
                if match_object is not None and len(match_object.groups()) >= 1:
                    live_id,type_id = self.get_channel_id(conn, match_object.group(1))
                    channel_id = match_object.group(1)
                    if live_id is None:
                        live_id,type_id = await self.set_youtube(conn, channel_id)
                # 下のelseはなんの意味があるんだ？(以降のやつも同じ...)
                else:
                    live_id,type_id = await self.set_youtube(conn, channel_id)
                if live_id is None:
                    # NicoLive
                    match_object = re.search(r'https://com.nicovideo.jp/community/(.+)$', channel_id)
                    if match_object is not None and len(match_object.groups()) >= 1:
                        live_id,type_id = self.get_channel_id(conn, match_object.group(1))
                        channel_id = match_object.group(1)
                        if live_id is None:
                            live_id,type_id = await self.set_nicolive(conn, channel_id)
                    else:
                        live_id,type_id = await self.set_nicolive(conn, channel_id)
                if live_id is None:
                    # Twitcasting
                    match_object = re.search(r'https://twitcasting.tv/(.+?)((?=/)|$)', channel_id)
                    if match_object is not None and len(match_object.groups()) >= 1:
                        live_id,type_id = self.get_channel_id(conn, match_object.group(1))
                        channel_id = match_object.group(1)
                        if live_id is None:
                            live_id,type_id = await self.set_twitcasting(conn, channel_id)
                    else:
                        live_id,type_id = await self.set_twitcasting(conn, channel_id)
                if live_id is None:
                    conn.commit()
                    self.read()
                    return '配信通知の登録に失敗しました(対応していないチャンネルIDです)'

            message = self.set_notification(conn, type_id, user_id, live_id, misskey_host, channel_id)
            conn.commit()
            self.read()
        return message

    def read_db(self):
        '''
        DBを再読込します

        Parameters
        ----------
        なし

        Returns
        ----------
        なし
        '''
        self.read()

    def list_live_notification(self, misskey_user_id:str, misskey_host:str=None, disp_all_flg:bool=False):
        '''
        登録した配信通知を表示します

        Parameters
        ----------
        misskey_user_id: str
            Misskeyのuser_id
        misskey_host: str
            Misskeyのhost
        disp_all_flg: bool
            全て表示するかどうか

        Returns
        ----------
        result_dict_list: list(result_dict)
            以下のdictを持つリスト
                notification_id: live notificationのid
                type: live notificationのtype_id
                title: チャンネルのタイトル
                channel_id: チャンネルのchannel_id
                channel: チャンネルのchannel_id
                recent_id: 最新の動画ID
                recent_movie_length: 最新の動画の長さ
                updated_at: 更新日時
        '''
        conn = sqlite3.connect(self.FILE_PATH)
        # userの状態チェック
        status = self._check_user_status(conn, misskey_host, misskey_user_id)
        if status == None:
            return 'あなたのデータがありません。`add <URL>`で配信通知を登録してください'
        elif status == self.STATUS_INVALID:
            return 'あなたの通知状態が無効になっています(何も通知されません)\n`toggle`で有効にできます'

        # hostの有無でwhere句を変更(hostがある場合はhostのやつ全部、そうでない場合は自分だけ)
        if misskey_user_id:
            if misskey_host is None:
                where = f'''user.misskey_user_id = '{misskey_user_id}' and user.misskey_host is Null'''
            else:
                where = f'''user.misskey_user_id = '{misskey_user_id}' and notification.misskey_host = '{misskey_host}' '''
        else:
            if misskey_host is None:
                where = f'notification.misskey_host is Null'
            else:
                where = f'''notification.misskey_host = '{misskey_host}' '''

        # notification(type,live,userを結合)を取得
        conn.row_factory = sqlite3.Row
        with conn:
            cur = conn.cursor()
            select_notification_sql = f'''
                            select notification.id as "id"
                                , type.name as "name"
                                , live.title as "title"
                                , live.channel_id as "channel_id"
                                , live.recent_id as "recent_id"
                                , live.recent_movie_length as "recent_movie_length"
                                , live.updated_at as "updated_at"
                                , notification.misskey_host as "misskey_host"
                                from notification
                                inner join type on notification.type_id = type.id
                                inner join user on notification.user_id = user.id
                                inner join live on notification.live_id = live.id
                                where {where}
                                order by notification.id, live.id
                            '''
            LOG.debug(select_notification_sql)
            cur.execute(select_notification_sql)
            notification_rows = cur.fetchmany(1000)
            result_dict_list = []
            for notification_row in notification_rows:
                misskey_host = f'''{notification_row['misskey_host']}''' if notification_row['misskey_host'] is not None else ''
                dt_updated_jst = datetime.datetime.fromisoformat(notification_row['updated_at'])
                dt_jst_text = dt_updated_jst.strftime(self.DATETIME_FORMAT)
                result_dict = {'notification_id': notification_row['id']
                                , 'type': notification_row['name']
                                , 'title': notification_row['title']
                                , 'channel_id': notification_row['channel_id']
                                , 'misskey_host': misskey_host
                                , 'recent_id': notification_row['recent_id']
                                , 'recent_movie_length': notification_row['recent_movie_length']
                                , 'updated_at': dt_jst_text}
                result_dict_list.append(result_dict)
        self.read()
        LOG.debug(result_dict_list)
        if len(result_dict_list) == 0:
            message = 'あなたのデータがありません。`add`で配信通知を登録してください'
            LOG.debug(message)
            return message
        return result_dict_list

    async def toggle_user_status(self, misskey_user_id:str, misskey_host:str=None):
        '''
        userのステータスをトグルします(INVALID⇔VALID)

        Parameters
        ----------
        misskey_user_id: str
            Misskeyのuser_id
        misskey_host: str

        Returns
        ----------
        message: str
            変更されたuserのステータスについてのメッセージ
        '''
        conn = sqlite3.connect(self.FILE_PATH)
        now = datetime.datetime.now(self.JST)
        # userの状態チェック
        status = self._check_user_status(conn, misskey_host, misskey_user_id)
        message = 'あなたのデータがありません。`add`で配信通知を登録してください'
        if misskey_host is None:
            update_sql = 'UPDATE user SET status = ?, updated_at = ? WHERE misskey_host is None and misskey_user_id = ?'
        else:
            update_sql = 'UPDATE user SET status = ?, updated_at = ? WHERE misskey_host = ? and misskey_user_id = ?'

        if status == None:
            return message
        with conn:
            cur = conn.cursor()
            if status == self.STATUS_INVALID:
                param = (self.STATUS_VALID, now, misskey_host, misskey_user_id)
                cur.execute(update_sql, param)
                message = 'あなたの通知状態を有効にしました\n`toggle`で無効にできます'
            else:
                param = (self.STATUS_INVALID, now, misskey_host, misskey_user_id)
                cur.execute(update_sql, param)
                message = 'あなたの通知状態を無効にしました\n`toggle`で有効にできます'
        conn.commit()
        self.read()
        return message

    async def delete_live_notification(self, misskey_user_host:str, misskey_user_id:str, channel_id:str):
        '''
        配信通知を削除(notification_channel_idがない場合はwhere句から削除。0以下の場合はDM扱いでwhere句追加)


        Parameters
        ----------
        misskey_user_host:str
        misskey_user_id: str
            Misskeyのuser_id
        channel_id: str
            channel_id(YouTubeのchannel_idやニコニコ動画のコミュニティID)

        Returns
        ----------
        message: str
            削除した配信通知についてのメッセージ
        '''
        conn = sqlite3.connect(self.FILE_PATH)
        user_id = self.get_user(conn, misskey_user_host, misskey_user_id)

        # YouTube @xxxxの変換、その後、チャンネル確認
        match_object = re.search(r'https://www.youtube.com/@(.+)$', channel_id)
        if match_object is not None and len(match_object.groups()) >= 1:
            LOG.debug(f'変換前->channel_id: {channel_id}')
            async with aiohttp.ClientSession() as session:
                headers={"accept-language": "ja-JP"}
                async with session.get(match_object.group(0), headers=headers) as r:
                    if r.status == 200:
                        html = await r.text()
                        match_object2 = re.search(r'"channelUrl":"(https://www.youtube.com/channel/.+?)"', html)
                        if match_object2 is not None and len(match_object2.groups()) >= 1:
                            channel_id = match_object2.group(1)
                            LOG.debug(f'変換後->channel_id: {channel_id}')
        # URLから変換
        match_object_youtube = re.search(r'https://www.youtube.com/channel/(.+)$', channel_id)
        match_object_nicovideo = re.search(r'https://com.nicovideo.jp/community/(.+)$', channel_id)
        match_object_twicas = re.search(r'https://twitcasting.tv/(.+?)((?=/)|$)', channel_id)
        if match_object_youtube is not None and len(match_object_youtube.groups()) >= 1:
            channel_id = match_object_youtube.group(1)
        elif match_object_nicovideo is not None and len(match_object_nicovideo.groups()) >= 1:
            channel_id = match_object_nicovideo.group(1)
        elif match_object_twicas is not None and len(match_object_twicas.groups()) >= 1:
            channel_id = match_object_twicas.group(1)
        live_id,type_id = self.get_channel_id(conn, channel_id)
        if live_id is None:
            return f'{channel_id}は配信通知に存在しません(正しいチャンネルIDを指定ください)'
        with conn:
            cur = conn.cursor()
            delete_param = (user_id, live_id)
            delete_sql = f'DELETE FROM notification WHERE user_id = ? and live_id = ?'
            cur.execute(delete_sql, delete_param)
            live_title,type_name = self.get_channel_name(conn, channel_id)
        conn.commit()
        self.read()
        return f'配信通知({channel_id}(user_id:{user_id}, live_id:{live_id}))を削除しました\n＊{live_title}({type_name})のこと\n　なお削除対象がなくても表示されるので、正確な情報は`list`で確認してください'

    async def set_filterword(self, misskey_host:str, misskey_user_id:str, filterword:str, misskey_username:str=None):
        '''
        フィルターワードを設定

        Parameters
        ----------
        misskey_host: str
        misskey_user_id: str
            Misskeyのuser_id
        filterword: str
            フィルターワード

        Returns
        ----------
        なし
        '''
        conn = sqlite3.connect(self.FILE_PATH)
        now = datetime.datetime.now(self.JST)
        # 空文字が来た場合、現在のフィルターワードを返却する
        db_filterword = self.get_user_filterword(conn, misskey_host, misskey_user_id)
        if filterword == '':
            return f'現在のfilterwordは「{db_filterword}」です'

        # メッセージの投稿者からuser.idを取得
        user_id = self.get_user(conn, misskey_host, misskey_user_id)

        # ホストとユーザー名を設定
        with conn:
            cur = conn.cursor()
            update_misskey_sql = f'UPDATE user SET misskey_host = ?, misskey_username, updated_at = ? WHERE id = ?'
            update_misskey_param = (misskey_host, misskey_username, now, user_id)
            cur.execute(update_misskey_sql, update_misskey_param)
            conn.commit()

    # フィルターワードがあれば、それを設定。説明文の設定も同様に指定
        if filterword != '':
            with conn:
                cur = conn.cursor()
                update_param = (filterword, now, user_id)
                update_sql = f'UPDATE user SET filter_words = ?, updated_at = ? WHERE id = ?'
                cur.execute(update_sql, update_param)
                conn.commit()
                filterword = f'に「{filterword}」を設定しました'
        else:
            # filterwordが空文字の場合、DBの文字列を表示
            filterword = f'は現在「{db_filterword}」が設定されています'
        self.read()
        return f'filterword{filterword} / user_id:{user_id})'

    async def logic_delete_user(self, user_id:int):
        '''
        userのステータスを無効にし、論理削除も行います(status:INVALID, system_status:DELETED)

        Parameters
        ----------
        user_id: str
            live-notification用user_id

        Returns
        ----------
        message: str
            変更されたuserのステータスについてのメッセージ
        '''
        conn = sqlite3.connect(self.FILE_PATH)
        now = datetime.datetime.now(self.JST)
        # userの状態チェック
        status = self._check_user_status_by_user_id(conn, user_id)
        update_sql = 'UPDATE user SET status = ?, system_status = ?, updated_at = ? WHERE id = ?'
        message = 'データがありません'
        if status == None:
            return message
        with conn:
            cur = conn.cursor()
            if status is not None:
                param = (self.STATUS_INVALID, self.SYSTEM_STATUS_DELETED, now, user_id)
                cur.execute(update_sql, param)
                message = 'ユーザーを削除しました'
                LOG.info(f'''<重要>userのステータス無効&論理削除 -> {str(user_id)}''')
        conn.commit()
        self.read()
        return message

    def _check_user_status(self, conn, misskey_host:str, misskey_user_id:str):
        '''
        userの状態を返却

        Parameters
        ----------
        conn: sqlite3.Connection
            SQLite データベースコネクション
        misskey_host: str
            Misskeyのhost
        misskey_user_id: str
            Misskeyのuser_id

        Returns
        ----------
        status: str
            live notificationのstatus(存在しない場合はNone)
        '''
        if misskey_host is None:
            select_user_sql = 'SELECT status FROM user WHERE misskey_host is Null and misskey_user_id = ?'
            select_user_value = (misskey_user_id,)
        else:
            select_user_sql = 'SELECT status FROM user WHERE misskey_host = ? and misskey_user_id = ?'
            select_user_value = (misskey_host, misskey_user_id,)
        with conn:
            cur = conn.cursor()
            cur.execute(select_user_sql, select_user_value)
            fetch = cur.fetchone()
            status = fetch[0] if fetch is not None else None
            if status is None:
                return None
            else:
                return status

    def _check_user_status_by_user_id(self, conn, user_id:int):
        '''
        userの状態を返却

        Parameters
        ----------
        conn: sqlite3.Connection
            SQLite データベースコネクション
        user_id: str
            live-notification用user_id

        Returns
        ----------
        status: str
            live notificationのstatus(存在しない場合はNone)
        '''
        select_user_sql = 'SELECT status FROM user WHERE id = ?'
        with conn:
            cur = conn.cursor()
            cur.execute(select_user_sql, (user_id,))
            fetch = cur.fetchone()
            status = fetch[0] if fetch is not None else None
            if status is None:
                return None
            else:
                return status

    def _str_truncate(self, string:str, length:int=2400, syoryaku:str='...'):
        '''
        文字列を切り詰める

        Parameters
        ----------
        string: str
            対象の文字列
        length: int
            切り詰め後の長さ
        syoryaku: str
            省略したとき表示する文字

        Returns
        ----------
        string: str
            切り詰められた文字列
        '''
        if string is None:
            return '(なし)'
        else:
            return string[:length] + (syoryaku if string[length:] else '')

    async def check_youtube_by_video_id(self, video_id:str):
        '''
        YouTubeのvideo_idからchannel_idを取り出す

        Parameters
        ----------
        video_id: str
            YouTubeのvideo_id(またはYouTubeの動画URL)

        Returns
        ----------
        channel_id: str
            YouTubeのchannel_id(UCなんとか)
        author: str
            YouTubeのauthor
        video_id: str
            YouTubeのvideo_id
        '''
        youtube_url,channel_id = None,None
        author = ''
        if video_id.startswith(self.YOUTUBE_VIDEO_URL):
            youtube_url = video_id
            video_id = video_id.replace(self.YOUTUBE_VIDEO_URL, '')
        elif video_id.startswith(self.YOUTUBE_LIVE_URL):
            youtube_url = video_id.replace(self.YOUTUBE_LIVE_URL, self.YOUTUBE_VIDEO_URL)
            video_id = video_id.replace(self.YOUTUBE_LIVE_URL, '')
        else:
            youtube_url = self.YOUTUBE_VIDEO_URL + video_id

        # 実際にアクセスしてみて、動画情報を取得
        async with aiohttp.ClientSession() as session:
            headers={"accept-language": "ja-JP"}
            async with session.get(youtube_url, headers=headers) as r:
                if r.status == 200:
                    html = await r.text()
                    # title
                    match_object = re.search(r'"title":{"simpleText":"(.+?)"}', html)
                    if match_object is not None and len(match_object.groups()) >= 1:
                        title = match_object.group(1)
                        LOG.debug(f'title:{title}')
                    # author
                    match_object = re.search(r'"viewCount":"\d+?","author":"(.+?)",', html)
                    if match_object is not None and len(match_object.groups()) >= 1:
                        author = match_object.group(1)
                        LOG.debug(f'author:{author}')
                    # channel_id
                    match_object = re.search(r'"channelId":"(.+?)",', html)
                    if match_object is not None and len(match_object.groups()) >= 1:
                        channel_id = match_object.group(1)
                        LOG.debug(f'channel_id:{channel_id}')
        if channel_id is not None:
            return channel_id,author,video_id
        else:
            return None,None,None

    async def get_youtube_length_mysef(self, youtube_url):
        # 初期化
        lengthSeconds=0

        # 実際にアクセスしてみて、動画情報を取得
        async with aiohttp.ClientSession() as session:
            headers={"accept-language": "ja-JP"}
            async with session.get(youtube_url, headers=headers) as r:
                if r.status == 200:
                    html = await r.text()
                    # lengthSeconds
                    match_object = re.search(r'"},"lengthSeconds":"(.+?)",', html)
                    if match_object is not None and len(match_object.groups()) >= 1:
                        lengthSecondsStr = match_object.group(1)
                        lengthSeconds = int(lengthSecondsStr) if type(lengthSecondsStr) is str else lengthSecondsStr
                        LOG.debug(f'lengthSeconds:{lengthSecondsStr}')
        return lengthSeconds

    def get_by_result_dict(self, type_name:str, result_dict:dict, channel_title:str='', message_suffix:str='の動画が追加されました！ #misskey-live-notification'):
        video_title = result_dict.get('title')
        watch_url = result_dict.get('watch_url')

        # プレミア公開フラグを作成
        seconds = result_dict.get('lengthSeconds')
        premia_flg = True
        if seconds is None or type(seconds) is str or str(seconds) == '0':
            premia_flg = False

        if result_dict.get('live_streaming_start_flg') is None:
            message = f'''{type_name}で{channel_title}さん{message_suffix}\n動画名: [{video_title}]({watch_url})'''
        elif result_dict.get('live_streaming_start_flg') is True:
            # YouTubeで予約配信していたものが配信開始された場合を想定
            if premia_flg is False:
                message = f'''{type_name}で{channel_title}さんの配信が開始されました(おそらく)！ #misskey-live-notification\n動画名: [{video_title}]({watch_url})'''
            # YouTubeで予約していたプレミア公開が開始された場合を想定
            else:
                message = f'''YouTubeで{channel_title}さんのプレミア公開が開始されました(おそらく)！ #misskey-live-notification\n動画名: [{video_title}]({watch_url})'''
        elif result_dict.get('live_streaming_start_flg') is False:
            # YouTubeで予約配信が追加された場合を想定
            if premia_flg is False:
                message = f'''{type_name}で{channel_title}さんの予約配信が追加されました！ #misskey-live-notification\n動画名: [{video_title}]({watch_url})'''
            else:
                message = f'''YouTubeで{channel_title}さんのプレミア公開が追加されました！ #misskey-live-notification\n動画名: [{video_title}]({watch_url})'''
            if result_dict.get('live_streaming_start_datetime') is not None:
                message += f'''\n配信予定日時は**{result_dict.get('live_streaming_start_datetime')}**です！'''
        else:
            # こない予定だが念の為
            message = f'''{type_name}で{channel_title}さん{message_suffix}\n動画名: [{video_title}]({watch_url})'''
        return video_title,watch_url,message

    def make_description(self, description_text: str, title: str, is_long: bool=False, length: int=setting.DESCRIPTION_LENGTH) -> str:
        '''
        説明文を生成する(短くする)

        Parameters
        ----------
        description_text: str
            説明文
        title: str
            タイトル
        is_long: bool
            長くするかどうか
        length: int
            切り詰め後の長さ

        Returns
        ----------
        string: str
            説明文
        '''
        if description_text:
            description_text = description_text.replace('\\n','\n').replace('\u3000', '  ')
        if not is_long:
            return f'''{self._str_truncate(description_text, length)} by {title}'''
        return f'''{description_text} by {title}'''

    def make_timestr(self, sec:int) -> str:
        '''
        時間を記載

        Parameters
        ----------
        sec: int
            秒数

        Returns
        ----------
        string: str
            時間(hh:mi:ss)
        '''
        if sec is None or sec == 0:
            return None
        m, s = divmod(sec, 60)
        h, m = divmod(m, 60)
        return f'''{h}:{m:02}:{s:02}'''

    def make_text_from_dict(self, description:str, result_dict:dict) -> str:
        '''
        result_dictからstrを作成

        Parameters
        ----------
        description: str
            説明文
        result_dict: dict
            様々な情報が入ったdict

        Returns
        ----------
        text: str
        '''
        if result_dict is None:
            return None
        text = ''
        if description:
            text = '> ' + description.replace('\n','\n> ')
        started_at = ''
        if result_dict.get('started_at'):
            started_at = result_dict.get('started_at')
            text += f'\n配信日時: {started_at}'
        updated_at = result_dict.get('updated_at')
        sec = result_dict.get('lengthSeconds', 'None')
        if updated_at:
            text += f'\n更新日時: {updated_at}'
        if sec is not None and type(sec) is int and sec > 0:
            movie_time = self.make_timestr(sec)
            if movie_time:
                text += f'\n動画の長さ: {movie_time}'
        if result_dict.get('isMembersOnly'):
            text += f'\n備考: メンバー限定コンテンツ'
        # if result_dict.get('thumbnail') is not None and str(result_dict.get('thumbnail')).startswith('http'):
            # text += f'\nthumbnail: {result_dict.get('thumbnail')}'
        return text

    def get_misskeyuser_by_notification_id(self, notification_id:int):
        '''
        notification_idからmisskey_user_idを取得

        Parameters
        ----------
        conn: sqlite3.Connection
            SQLite データベースコネクション
        notification_id: int
            live notificationのid

        Returns
        ----------
        misskey_user_id: str
            Misskeyのuser_id
        '''
        select_user_sql = '''
            SELECT user.misskey_host, user.misskey_user_id, user.misskey_username, user.filter_words
            FROM notification inner join user on notification.user_id = user.id WHERE notification.id = ? and user.status = ?
            '''
        conn = sqlite3.connect(self.FILE_PATH)
        with conn:
            cur = conn.cursor()
            cur.execute(select_user_sql, (notification_id,self.STATUS_VALID,))
            fetch_rows = cur.fetchmany(500)
            return fetch_rows

    async def post_misskey(self, post_text:str):
        headers = {
            'Authorization': f'Bearer {setting.MISSKEY_TOKEN}'
            , 'Content-Type': 'application/json'
        }
        # data = {
        #     'visibility': 'public'
        #     , 'localOnly': False
        #     , 'text': post_text
        # }
        data = {
            'text': post_text
        }
        async with aiohttp.ClientSession() as session:
            async with session.post(f'{setting.MISSKEY_URL}/api/notes/create', headers=headers, json=data) as r:
                if r.status == 200:
                    return await r.text()