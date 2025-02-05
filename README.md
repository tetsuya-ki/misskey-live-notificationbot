# このBotについて

- Misskeyで配信通知をするBotです(ニコ生、YouTube、ツイキャスに対応)
- MisskeyにはDiscordみたいなスラッシュコマンドがないので、コマンドを覚える必要があります
- 現在のバージョンだと文字列長すぎたり、YouTubeにあるメンションそのままもってきたりして、不審なBot扱いされちゃうかも……
  - なんかそういう扱いされて悲しくなって開発中断中です(2025/02/05づけ)
  - addしかまじめに動いているところ確認してないかも

## 機能

### `add <ID>`

- 配信通知を登録します
- 必須のオプション(1つ)
  - live_channel_id(配信通知対象のチャンネルIDかURL)
    - ニコニコ生放送の場合は`coXXXXXX`の部分
      - coは省略可
      - または、コミュニティのURL: `https://com.nicovideo.jp/community/coXXXXXX`
    - YouTubeの場合は、`UCxxxxxxx`の部分
      - または、チャンネルのURL: `https://www.youtube.com/channel/UCxxxxxxx`
    - ツイキャスの場合は、`xxxxxxx`の部分
      - または、ユーザーページのURL: `https://twitcasting.tv/xxxxxxx`

### `list`

- 配信通知を確認します
- オプション
  - disp_all_flag
    - すべて表示
      - 自分が登録した配信通知をすべて表示します(DMでは常にコチラが実行されます)
    - コマンドを実行するギルドへ登録した配信通知のみ表示(デフォルト)
      - コマンドを実行するギルドに自分が登録した配信通知のみ表示します

### `delete <ID>`

- 配信通知を削除します
- 必須のオプション(1つ)
  - live_channel_id(配信通知対象のチャンネルID)
    - ニコニコ生放送の場合は`coXXXXXX`の部分
      - coは省略可
      - または、コミュニティのURL: `https://com.nicovideo.jp/community/coXXXXXX`
    - YouTubeの場合は、`UCxxxxxxx`の部分
      - または、チャンネルのURL: `https://www.youtube.com/channel/UCxxxxxxx`
    - ツイキャスの場合は、`xxxxxxx`の部分
      - または、ユーザーページのURL: `https://twitcasting.tv/xxxxxxx`

### `toggle`

- 配信通知のON/OFFを切り替えます
  - 配信通知したくない場合に実行します(一時的に通知しない場合などにオススメします)

### `filterword`

- フィルターする文字列(コンマ区切りで複数文字列設定可能)、説明文(長さ)を設定します
  - 新着配信があった際、通知しない動画の文字列を指定します
    - 動画タイトルと動画説明に、フィルター文字列が含まれている場合、Botはそれを通知しません
    - 個人ごとに設定されます(チャンネルごとへの設定はできません)
  - デフォルトの説明文(長さ)は30文字に制限されていますが、このコマンドで全文に変更できます
- オプション
  - filterword
    - 条件: 指定した場合
      - フィルターする文字列を設定します
      - 「,」のように指定することで、フィルターワードなしに変更できます
    - 条件: 未指定
      - 現在設定されているフィルターワードを表示します

### `task-check`

- BotのTaskが正常に動いているかチェックします(もし止まってたらTaskを開始します)

### その他のコマンドは検討中です

## 環境変数

### MISSKEY_URL

- 必須です。あなたのMisskey Botが動作するMisskeyのURLを記載ください
- 例: MISSKEY_URL="https://misskey.example.com"

### MISSKEY_TOKEN

- 必須です。あなたのMisskey Botのトークンを記載（トークンは厳重に管理し、公開されないよう配慮すること！）
- 例: DISCORD_TOKEN="fdj2iur928u42q4u239858290"

### LOG_LEVEL

- ログレベル(DEBUG/INFO/WARNING/ERROR)
- 例: LOG_LEVEL="INFO"

### EXCLUDE_NICONICO

- ニコニコ動画を無視するか
  - 2024年にニコニコ動画が落ちてた時期があったため
- 例: EXCLUDE_NICONICO=TRUE

### PUBSUB_SUBSCRIBE_EXECUTE_FIRST

- PubSub登録を最初にするか(未指定の場合はTrue扱い)
  - Falseにした場合、次回登録する(頻繁に登録したくない場合にFalseとする)
- 例: PUBSUB_SUBSCRIBE_EXECUTE_FIRST=False

### CALLBACK_URL

- PubSubHubbub Hubからのリクエストに応答するURL(公開されている必要あり)
- 例: CALLBACK_URL="https://xxxxx.trycloudflare.com"

### PORT

- ローカルで受信するポート番号。何かわからない場合は8081のままがいいです(以下では8081として書いてます)
- 例: PORT=8081

### OVERDUE_DATE_NUM=1

- 予約配信とかで遅れをどこまで許容するか、みたいなやつだったと思います
- 例: OVERDUE_DATE_NUM=1

### デフォルトでいいやつら

```txt
YOUTUBE_URL="https://www.youtube.com/xml/feeds/videos.xml?channel_id="
YOUTUBE_FEEDS_URL="https://www.youtube.com/feeds/videos.xml?channel_id="
YOUTUBE_VIDEO_URL="https://www.youtube.com/watch?v="
```

## 動かし方

- 以下に記載(2パターン例示)

### 前提

- [Poetry](https://python-poetry.org/)がインストールされていること
- [Google PubSubHubbub Hub](https://pubsubhubbub.appspot.com/)からのリクエストに応答できること(以下どちらかが簡単)
  1. [ngrok](https://ngrok.com/)がインストールされていること
     - `export PORT=8081;ngrok http http://localhost:${PORT}`
  2. [cloudflared](https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/downloads/)がインストールされていること
     - `export PORT=8081;cloudflared tunnel --url localhost:${PORT}/handler`
- `.env`が作成されていること

### 動かす

#### ngrokパターン

- 以下のコマンドを実行

- `.env`で指定したのが8081の場合(なぜか自分のMacだとこうしないとおかしい感じになる)

```sh
# Terminal1で実行
export PORT=8081
ngrok http http://localhost:${PORT}
# https://xxxxxxxxx.ngrok-free.app を .envのCALLBACK_URLに記載

# Terminal2で実行
poetry install
export PORT=8081
poetry run python misskey-live-notificationbot.py
```

#### cloudflaredパターン

- 以下のコマンドを実行

- `.env`で指定したのが8081の場合(なぜか自分のMacだとこうしないとおかしい感じになる)

```sh
# Terminal1で実行
export PORT=8081;
cloudflared tunnel --url 127.0.0.1:${PORT}/handler --protocol http2 --retries 10 --logfile "Log/`date +%Y%m%d`_cloudflared.log"
# https://xxxxxxxxx.trycloudflare.com を .envのCALLBACK_URLに記載

# Terminal2で実行
poetry install
export PORT=8081
poetry run python misskey-live-notificationbot.py
```
