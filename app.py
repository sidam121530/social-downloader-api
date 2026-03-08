from flask import Flask, request, jsonify
import yt_dlp
import tempfile
import os
import threading
import time

app = Flask(__name__)

# 임시 파일 자동 정리 (1시간 후)
def cleanup(path, delay=3600):
    def _clean():
        time.sleep(delay)
        try:
            os.remove(path)
        except:
            pass
    threading.Thread(target=_clean, daemon=True).start()

@app.route('/info', methods=['POST'])
def get_info():
    """URL에서 미디어 정보만 추출 (다운로드 URL 반환)"""
    data = request.get_json()
    url = data.get('url', '').strip()
    if not url:
        return jsonify({'error': 'URL이 필요합니다'}), 400

    ydl_opts = {
        'quiet': True,
        'no_warnings': True,
        'skip_download': True,
        'format': 'bestvideo[ext=mp4]+bestaudio[ext=m4a]/best[ext=mp4]/best',
    }

    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=False)

            # 플레이리스트인 경우 첫 번째 항목
            if info.get('_type') == 'playlist':
                info = info['entries'][0]

            # 최적 형식 URL 찾기
            media_url = None
            media_type = 'video'
            ext = 'mp4'

            # formats에서 최고 화질 mp4 선택
            formats = info.get('formats', [])
            mp4_formats = [f for f in formats if f.get('ext') == 'mp4' and f.get('url')]

            if mp4_formats:
                # 비트레이트 기준 정렬
                mp4_formats.sort(key=lambda x: x.get('tbr') or x.get('vbr') or 0, reverse=True)
                media_url = mp4_formats[0]['url']
            elif info.get('url'):
                media_url = info['url']
                ext = info.get('ext', 'mp4')

            # 이미지 콘텐츠 처리
            if not media_url or info.get('ext') in ('jpg', 'jpeg', 'png', 'webp'):
                media_url = info.get('thumbnail') or info.get('url')
                media_type = 'image'
                ext = 'jpg'

            if not media_url:
                return jsonify({'error': '다운로드 가능한 미디어를 찾지 못했습니다'}), 404

            return jsonify({
                'status': 'ok',
                'media_url': media_url,
                'media_type': media_type,
                'ext': ext,
                'title': info.get('title', 'download'),
                'thumbnail': info.get('thumbnail'),
                'duration': info.get('duration'),
                'uploader': info.get('uploader'),
            })

    except yt_dlp.utils.DownloadError as e:
        msg = str(e)
        if 'Private' in msg or 'Login' in msg:
            return jsonify({'error': '비공개 콘텐츠 - 로그인이 필요합니다'}), 403
        return jsonify({'error': f'다운로드 오류: {msg}'}), 400
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/health', methods=['GET'])
def health():
    return jsonify({'status': 'ok', 'service': 'social-downloader-api'})

if __name__ == '__main__':
    port = int(os.environ.get('PORT', 5000))
    app.run(host='0.0.0.0', port=port)
