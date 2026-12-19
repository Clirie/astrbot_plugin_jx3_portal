"""RSSHub JSON Feed -> existing Weibo card data. No personal login is used."""
from datetime import datetime
from email.utils import format_datetime
from urllib.parse import urlsplit
import re
from bs4 import BeautifulSoup


def mid_from_bid(bid):
    alphabet = '0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ'
    chunks = []
    for end in range(len(bid), 0, -4):
        value = 0
        for char in bid[max(0, end-4):end]: value = value * 62 + alphabet.index(char)
        chunks.append(str(value).zfill(7) if end > 4 else str(value))
    return ''.join(reversed(chunks))


def feed_posts(feed, uid):
    posts = []
    for item in feed.get('items', []):
        url = item.get('url') or item.get('id', '')
        match = re.fullmatch(r'https://(?:www\.)?weibo\.com/' + re.escape(uid) + r'/([A-Za-z0-9]+)', url)
        if not match: continue
        bid = match[1]
        date = datetime.fromisoformat(item['date_published'].replace('Z', '+00:00'))
        soup = BeautifulSoup(item.get('content_html') or item.get('content_text', ''), 'html.parser')
        pictures = []
        for image in soup.find_all('img'):
            src = image.get('src', '')
            if image.find_parent('span'): continue
            if urlsplit(src).scheme == 'https' and (urlsplit(src).hostname or '').endswith('.sinaimg.cn') and src not in pictures: pictures.append(src)
        for video in soup.find_all('video'):
            poster = video.get('poster', '')
            if not pictures and urlsplit(poster).scheme == 'https' and (urlsplit(poster).hostname or '').endswith('.sinaimg.cn'): pictures.append(poster)
            video.decompose()
        for tag in soup.find_all(['script', 'style', 'img', 'iframe', 'object', 'source']): tag.decompose()
        for br in soup.find_all('br'): br.replace_with('\n')
        quoted = soup.find('blockquote')
        retweet = None
        if quoted:
            quoted.extract()
            text = quoted.get_text(' ', strip=True)
            name = text.removeprefix('- 转发').split(':', 1)[0].strip()
            retweet = {'user': {'screen_name': name}, 'text_raw': text, '_rss': True}
        author = (item.get('authors') or [{}])[0]
        post = {'id':mid_from_bid(bid), 'mblogid':bid, 'created_at':format_datetime(date), 'text_raw':soup.get_text().replace('\u200b', '').strip(), 'user':{'id':uid,'screen_name':author.get('name',''),'avatar_hd':author.get('avatar') or feed.get('icon','')}, 'pic_ids':[str(i) for i in range(len(pictures))], 'pic_infos':{str(i):{'large':{'url':url},'original':{'url':url}} for i,url in enumerate(pictures)}, '_rss':True}
        if retweet: post['retweeted_status'] = retweet
        posts.append(post)
    return sorted(posts, key=lambda post:datetime.strptime(post['created_at'], '%a, %d %b %Y %H:%M:%S %z').timestamp(), reverse=True)

