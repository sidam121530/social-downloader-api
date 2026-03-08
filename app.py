from flask import Flask, request, jsonify, Response
import yt_dlp
import tempfile
import os
import threading
import time

app = Flask(__name__)

# ─── 업데이트 체크 (시작 시 1회) ────────────────────────────────────
def auto_update_ytdlp():
    """서버 시작 시 yt-dlp를 최신 버전으로 자동 업데이트"""
    try:
        import subprocess
        subprocess.run(
            ['pip', 'install', '--upgrade', 'yt-dlp', '-q'],
            timeout=60, capture_output=True
        )
        print('[yt-dlp] Auto-update complete')
    except Exception as e:
        print(f'[yt-dlp] Auto-update skipped: {e}')

threading.Thread(target=auto_update_ytdlp, daemon=True).start()

# ─── 공통 yt-dlp 옵션 ────────────────────────────────────────────────
BASE_OPTS = {
    'quiet': True,
    'no_warnings': True,
    'noplaylist': True,
    # 인스타그램/틱톡 등 봇 우회
    'http_headers': {
        'User-Agent': (
            'Mozilla/5.0 (Linux; Android 12; Pixel 6) '
            'AppleWebKit/537.36 (KHTML, like Gecko) '
            'Chrome/120.0.0.0 Mobile Safari/537.36'
        ),
    },
}

def get_ydl_opts(extra=None):
    opts = dict(BASE_OPTS)
    if extra:
        opts.update(extra)
    return opts


# ─── /health ─────────────────────────────────────────────────────────
@app.route('/health', methods=['GET'])
def health():
    import yt_dlp as _ydl
    return jsonify({
        'status': 'ok',
        'service': 'social-downloader-api',
        'yt_dlp_version': _ydl.version.__version__,
    })


# ─── /info ───────────────────────────────────────────────────────────
@app.route('/info', methods=['POST'])
def get_info():
    """메타데이터만 반환 (썸네일, 제목 등 미리보기용)"""
    data = request.get_json()
    url = (data or {}).get('url', '').strip()
    if not url:
        return jsonify({'error': 'URL이 필요합니다'}), 400

    opts = get_ydl_opts({'skip_download': True})
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=False)
            if info.get('_type') == 'playlist':
                info = info['entries'][0]

        return jsonify({
            'status': 'ok',
            'title': info.get('title', 'download'),
            'thumbnail': info.get('thumbnail'),
            'duration': info.get('duration'),
            'uploader': info.get('uploader'),
            'ext': info.get('ext', 'mp4'),
            'media_type': 'image' if info.get('ext') in ('jpg', 'jpeg', 'png', 'webp') else 'video',
        })
    except yt_dlp.utils.DownloadError as e:
        msg = str(e)
        if 'Private' in msg or 'Login' in msg or 'login' in msg:
            return jsonify({'error': '비공개 콘텐츠입니다. 로그인이 필요해요.'}), 403
        return jsonify({'error': f'추출 실패: {msg[:200]}'}), 400
    except Exception as e:
        return jsonify({'error': str(e)[:200]}), 500


# ─── /download ───────────────────────────────────────────────────────
@app.route('/download', methods=['GET'])
def download_media():
    """
    GET /download?url=<encoded_url>
    서버가 yt-dlp로 직접 다운로드 후 앱에 스트리밍.
    FileSystem.downloadAsync 는 GET 전용이므로 쿼리 파라미터 사용.
    """
    url = request.args.get('url', '').strip()
    if not url:
        return jsonify({'error': 'URL이 필요합니다'}), 400

    tmp_dir = tempfile.mkdtemp()
    out_tmpl = os.path.join(tmp_dir, '%(id)s.%(ext)s')

    opts = get_ydl_opts({
        'format': 'bestvideo[ext=mp4][height<=1080]+bestaudio[ext=m4a]/best[ext=mp4]/best',
        'outtmpl': out_tmpl,
        'merge_output_format': 'mp4',
        'postprocessors': [{
            'key': 'FFmpegVideoConvertor',
            'preferedformat': 'mp4',
        }],
        # 최대 파일 크기 200MB 제한
        'max_filesize': 200 * 1024 * 1024,
    })

    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=True)
            if info.get('_type') == 'playlist':
                info = info['entries'][0]

        # 다운로드된 파일 찾기
        downloaded = None
        for fname in os.listdir(tmp_dir):
            fpath = os.path.join(tmp_dir, fname)
            if os.path.isfile(fpath) and os.path.getsize(fpath) > 0:
                downloaded = fpath
                break

        if not downloaded:
            return jsonify({'error': '파일을 찾지 못했습니다'}), 500

        ext = os.path.splitext(downloaded)[1].lstrip('.')
        mime = 'video/mp4' if ext == 'mp4' else (
            'image/jpeg' if ext in ('jpg', 'jpeg') else
            'image/png' if ext == 'png' else
            'application/octet-stream'
        )
        filename = f"download_{int(time.time())}.{ext}"
        file_size = os.path.getsize(downloaded)

        def stream_and_cleanup(path, tmp):
            try:
                with open(path, 'rb') as f:
                    while True:
                        chunk = f.read(64 * 1024)  # 64KB
                        if not chunk:
                            break
                        yield chunk
            finally:
                # 전송 후 임시 파일 삭제
                try:
                    os.remove(path)
                    os.rmdir(tmp)
                except Exception:
                    pass

        headers = {
            'Content-Disposition': f'attachment; filename="{filename}"',
            'Content-Length': str(file_size),
            'Content-Type': mime,
        }
        return Response(
            stream_and_cleanup(downloaded, tmp_dir),
            status=200,
            headers=headers,
            direct_passthrough=True,
        )

    except yt_dlp.utils.DownloadError as e:
        msg = str(e)
        # 임시 폴더 정리
        try:
            import shutil
            shutil.rmtree(tmp_dir, ignore_errors=True)
        except Exception:
            pass
        if 'Private' in msg or 'Login' in msg or 'login' in msg:
            return jsonify({'error': '비공개 콘텐츠입니다. 로그인이 필요해요.'}), 403
        if 'Unsupported URL' in msg:
            return jsonify({'error': '지원하지 않는 URL 형식이에요.'}), 400
        return jsonify({'error': f'다운로드 실패: {msg[:200]}'}), 400
    except Exception as e:
        try:
            import shutil
            shutil.rmtree(tmp_dir, ignore_errors=True)
        except Exception:
            pass
        return jsonify({'error': str(e)[:200]}), 500


if __name__ == '__main__':
    port = int(os.environ.get('PORT', 5000))
    app.run(host='0.0.0.0', port=port)
