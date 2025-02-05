from datetime import timedelta, timezone
from logging import getLogger
from collections import Counter
from .modules.live_notification import LiveNotification
from .modules import setting
from discord.ext import tasks
from mipa.ext import commands
from mipa.ext.commands.bot import Bot
from mipa.ext.commands.context import Context
from mipac.models.note import Note

import datetime, re

LOG = getLogger('livenotificationcog')
LOG.setLevel(setting.LOG_LEVEL)

# コグとして用いるクラスを定義。
class LiveNotificationCog(commands.Cog):

    # LiveNotificationCogクラスのコンストラクタ。Botを受取り、インスタンス変数として保持。
    def __init__(self, bot):
        self.bot = bot
        self.liveNotification = LiveNotification(bot)
        self.JST = timezone(timedelta(hours=+9), 'JST')
        self.FILTERWORD_MAX_SIZE = 1500
        self.task_is_excuting = False
        self.on_ready.start()

    # 読み込まれた時の処理
    @tasks.loop(count=1)
    async def on_ready(self):
        await self.liveNotification.prepare()  # dbを作成
        LOG.info(f'SQlite準備完了')
        if not self.printer.is_running():
            self.task_is_excuting = False
            await self.printer.start()
        elif self.task_is_excuting:
            self.task_is_excuting = False
            self.printer.cancel()
            self.printer.restart()

    @tasks.loop(seconds=120.0)
    async def printer(self):
        now = datetime.datetime.now(self.JST)
        # すでに起動していたら、何もしない
        if self.task_is_excuting:
            LOG.warning(f'printer is already kicked.({now})')
            return
        else:
            # 実行中とする
            LOG.info(f'printer is kicked.({now})')
            self.task_is_excuting = True

        try:
            # liveの分だけ確認していく
            task_count = 0
            task_count_all = 0
            for live in self.liveNotification.live_rows:
                result_dict_list = None
                if live['type_id'] == self.liveNotification.TYPE_YOUTUBE:
                    live_youtube_list = self.liveNotification.get_live_youtube(live['channel_id'])
                    if live_youtube_list:
                        # TODO:お試しで表示しておく。
                        LOG.info(f'''{live['channel_id']}: list num -> {str(len(live_youtube_list))}''')
                        for live_youtube in live_youtube_list:
                            result_dict_list = await self.liveNotification.get_youtube(live_youtube[0], live_youtube[1], None, True)
                            task_count += 1
                            task_count_all += 1
                    message_suffix = 'の動画が追加されました！ #misskey-live-notification'
                elif live['type_id'] == self.liveNotification.TYPE_NICOLIVE and not setting.EXCLUDE_NICONICO:
                    result_dict_list = await self.liveNotification.get_nicolive(live['channel_id'], live['recent_id'])
                    task_count_all += 1
                    # ループ中に何度も更新しないように、最新の動画を更新しておく
                    if result_dict_list is not None and len(result_dict_list) > 0:
                        task_count = task_count + 1
                    message_suffix = 'の配信が開始されました！ #misskey-live-notification'
                elif live['type_id'] == self.liveNotification.TYPE_TWITCASTING:
                    result_dict_list = await self.liveNotification.get_twitcasting(live['channel_id'], live['recent_id'])
                    task_count_all += 1
                    message_suffix = 'の配信が開始されました！ #misskey-live-notification'
                    # ループ中に何度も更新しないように、最新の動画を更新しておく
                    if result_dict_list is not None and len(result_dict_list) > 0:
                        task_count = task_count + 1

                if result_dict_list is None or len(result_dict_list) == 0:
                    continue
                else:
                    # notificationの分だけ確認していく
                    for notification in self.liveNotification.notification_rows:
                        if live['id'] == notification['live_id']:
                            for result_dict in result_dict_list:
                                # いろいろ設定
                                video_title,watch_url,message = self.liveNotification.get_by_result_dict(notification['name'], result_dict,live['title'], message_suffix)

                                # 説明文短縮処理
                                description = self.liveNotification.make_description(result_dict.get('description'), live['title'], 'True')
                                LOG.info(description)

                                # メンション処理
                                mention = ''
                                misskey_user_rows = self.liveNotification.get_misskeyuser_by_notification_id(notification['id'])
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
                                    LOG.info({misskey_user[0]} is not None)
                                    if misskey_user[0]:
                                        mention += f'''@{misskey_user[2]}@{misskey_user[0]} '''
                                    else:
                                        mention += f'''@{misskey_user[2]} '''

                                message += '\n' + self.liveNotification.make_text_from_dict(description, result_dict)

                                try:
                                    await self.liveNotification.post_misskey(f'{mention} {message}')
                                    LOG.info(f'''{notification['name']}を通知({mention})-> {watch_url}''')
                                except Exception as e:
                                    LOG.error(f'''{notification['name']}でエラーが発生{watch_url}''')
                                    LOG.error(e)
            after = datetime.datetime.now(self.JST)
            sec = after - now
            # notificationを全て通知したら、ログを出力 & task_is_excutingをFalseにする
            LOG.info(f'task is finished.{str(sec.seconds)}[sec].tasks={str(task_count)}.tasks(all)={str(task_count_all)}.')
            self.task_is_excuting = False
        except Exception as e:
            if 'notification' in locals() and notification is not None:
                LOG.error('なにかエラーが発生')
                LOG.error(notification)
            else:
                LOG.error('不明なエラーが発生')
            LOG.error(e)
            self.printer.cancel()
            self.printer.restart()
            self.task_is_excuting = False
        finally:
            pass

    @commands.mention_command(regex=r'[Aa]dd (.+)')
    async def live_notification_add(self, ctx: Context, liveadd:str):
        '''
        配信通知(YouTube,ニコ生,ツイキャス)を作成する
        ubeかニコ生のチャンネルID、またはツイキャスユーザーID。もしくはURL(＊非公開のニコ生コミュニティは登録失敗します)
        '''
        LOG.info('live-notificationをaddするぜ！')
        await self.check_printer_is_running()

        # id, username, hostあたり？
        # 実際の処理(live_notification.pyでやる)
        msg = await self.liveNotification.register_live_notification(ctx.message.user.host, ctx.message.user.username, ctx.message.user.id, liveadd)
        if ctx:
            await ctx.message.api.action.reply(text=msg, visibility=ctx.message.visibility, visible_user_ids=ctx.message.visible_user_ids, local_only=ctx.message.local_only)
        elif note:
            await note.api.action.reply(msg)

    @commands.mention_command(regex=r'[Rr]ead')
    async def live_notification_read(self,ctx: Context):
        LOG.info('live-notificationのDBを再読込するぜ！')
        await self.check_printer_is_running()
        self.liveNotification.read_db()
        if ctx:
            await ctx.message.api.action.reply(text='再読込しました!', visibility=ctx.message.visibility, visible_user_ids=ctx.message.visible_user_ids, local_only=ctx.message.local_only)

    @commands.mention_command(regex=r'[Tt]ask-?[Cc]heck')
    async def _live_task_check(self, ctx: Context):
        LOG.info('live-notificationのTaskを確認するぜ！')
        msg = await self.check_printer_is_running()
        if ctx:
            await ctx.message.api.action.reply(text=msg, visibility=ctx.message.visibility, visible_user_ids=ctx.message.visible_user_ids, local_only=ctx.message.local_only)

    @commands.mention_command(regex=r'[Ll]ist ?(.*)')
    async def live_notification_list(self, ctx: Context, list:str):
        LOG.info('live-notificationを確認するぜ！')
        await self.check_printer_is_running()
        LOG.info(f'list{list}')

        disp_all_flg, host_flg = False, False
        if list.find('all') != -1 or list.find('すべて') != -1 or list.find('全て') != -1:
            disp_all_flg = True
        elif list.find('host') != -1 or list.find('サーバー') != -1 or list.find('server') != -1:
            host_flg = True
        host = None if not host_flg or not ctx.message.user.host else ctx.message.user.host

        result = self.liveNotification.list_live_notification(ctx.message.user.id, host, disp_all_flg)
        # エラーメッセージの場合、str型で返却。それ以外はリスト(辞書型が格納されている)
        if isinstance(result, str):
            if ctx:
                await ctx.message.api.action.reply(text=result, visibility=ctx.message.visibility, visible_user_ids=ctx.message.visible_user_ids, local_only=ctx.message.local_only)
        else:
            msg = '**配信通知(YouTube,ニコ生)のリスト**\n'
            for result_dict in result:
                msg += f'''id: {result_dict['notification_id']} 種類: {result_dict.get('type')} 配信者: {result_dict.get('title')}\nチャンネルID: {result_dict.get('channel_id')} 最新動画ID: {result_dict.get('recent_id')} 更新日時: {result_dict.get('updated_at')}\n'''
            if ctx:
                await ctx.message.api.action.reply(text=self.liveNotification._str_truncate(msg) + ' #misskey-live-notification', visibility=ctx.message.visibility, visible_user_ids=ctx.message.visible_user_ids, local_only=ctx.message.local_only)

    @commands.mention_command(regex=r'([Tt]oggle)|([Ss]witch)')
    async def live_notification_toggle(self, ctx: Context):
        LOG.info('live-notificationをトグルで切り替えるぜ！')
        await self.check_printer_is_running()
        msg = await self.liveNotification.toggle_user_status(ctx.message.user.host, ctx.message.user.username, ctx.message.user.id)
        if ctx:
            await ctx.message.api.action.reply(text=msg, visibility=ctx.message.visibility, visible_user_ids=ctx.message.visible_user_ids, local_only=ctx.message.local_only)

    @commands.mention_command(regex=r'([Dd]elete (.+)')
    async def live_notification_delete(self, ctx: Context, delete:str):
        LOG.info('live-notificationを削除するぜ！')
        await self.check_printer_is_running()
        msg = await self.liveNotification.delete_live_notification(ctx.message.user.host, ctx.message.user.id, delete)

    @commands.mention_command(regex=r'[Ff]ilter ?(.*)')
    async def live_notification_set_filterword(self, ctx: Context, filterword:str):
        LOG.info('filterwordを設定するぜ！')
        await self.check_printer_is_running()
        result = await self.liveNotification.set_filterword(ctx.message.user.host, ctx.message.user.id, filterword, ctx.message.user.username)
        if ctx:
            await ctx.message.api.action.reply(text=result, visibility=ctx.message.visibility, visible_user_ids=ctx.message.visible_user_ids, local_only=ctx.message.local_only)


    @commands.mention_command(regex=r'([Cc]heck (.+)')
    async def live_notification_video_check(self,ctx: Context, video_id:str):
        LOG.info('live-notificationの動画をcheckするぜ！')
        await self.check_printer_is_running()

        channel_id, auhor_name, video_id = await self.liveNotification.check_youtube_by_video_id(video_id)
        if channel_id is not None:
            result_dict_list = await self.liveNotification.get_youtube(channel_id, video_id, datetime.datetime.now(self.JST))
            if result_dict_list is not None and len(result_dict_list) > 0:
                for result_dict in result_dict_list:
                    _,_,message = self.liveNotification.get_by_result_dict('YouTube', result_dict, auhor_name)
                    description = self.liveNotification.make_description(result_dict.get('description'), auhor_name)
                    LOG.info(description)
                    message += self.liveNotification.make_text_from_dict(description, result_dict)
                    if ctx:
                        await ctx.message.api.action.reply(text=message, visibility=ctx.message.visibility, visible_user_ids=ctx.message.visible_user_ids, local_only=ctx.message.local_only)
            else:
                if ctx:
                    await ctx.message.api.action.reply(text='何もありませんでした', visibility=ctx.message.visibility, visible_user_ids=ctx.message.visible_user_ids, local_only=ctx.message.local_only)
        else:
            if ctx:
                await ctx.message.api.action.reply(text='チェック対象外です。`add <URL>`で事前に登録ください', visibility=ctx.message.visibility, visible_user_ids=ctx.message.visible_user_ids, local_only=ctx.message.local_only)

    async def check_printer_is_running(self):
        now = datetime.datetime.now(self.JST)
        if not self.printer.is_running():
            msg = 'Taskが停止していたので再起動します。'
            LOG.info(msg)
            self.task_is_excuting = False
            await self.printer.start()
            LOG.warning(f'printer restart.({now})')
            return msg
        else:
            return 'Taskは問題なく起動しています。'

    async def create_dm(self, misskey_username:int):
        notification_user = self.bot.get_user(misskey_username)
        text = notification_user or ''
        if notification_user is None:
            notification_user = await self.bot.fetch_user(misskey_username)
            text = notification_user or ''
        LOG.debug(f'user id :{misskey_username}, user:{text}')
        return await notification_user.create_dm()

# Bot本体側からコグを読み込む際に呼び出される関数。
async def setup(bot):
    LOG.info('LiveNotificationBotを読み込む！')
    await bot.add_cog(LiveNotificationCog(bot))  # LiveNotificationにBotを渡してインスタンス化し、Botにコグとして登録する。
