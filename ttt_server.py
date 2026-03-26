import argparse, signal, socket, threading
from dataclasses import dataclass, field

shutdown = threading.Event()
clients, rooms = [], {}
clients_lock = threading.Lock()
rooms_lock = threading.Lock()
server_sock = None
LINES = ((0,1,2),(3,4,5),(6,7,8),(0,3,6),(1,4,7),(2,5,8),(0,4,8),(2,4,6))


def log(msg):
    print(f'[SERVER] {msg}')


def close_sock(sock):
    for fn in (lambda: sock.shutdown(socket.SHUT_RDWR), sock.close):
        try: fn()
        except OSError: pass


def winner(board):
    for a, b, c in LINES:
        if board[a] != '.' and board[a] == board[b] == board[c]:
            return board[a]


def board_view(board):
    s = ''.join(board)
    return f'{s[0:3]}/{s[3:6]}/{s[6:9]}'


@dataclass
class Client:
    sock: socket.socket
    addr: tuple
    nick: str | None = None
    room: str | None = None
    sym: str | None = None
    active: bool = True
    lock: threading.Lock = field(default_factory=threading.Lock)

    def send(self, text: str):
        if not self.active:
            return
        try:
            with self.lock:
                self.sock.sendall((text + '\n').encode())
        except OSError:
            self.active = False


@dataclass
class Room:
    name: str
    players: dict = field(default_factory=dict)
    board: list = field(default_factory=lambda: ['.'] * 9)
    turn: str = 'X'
    status: str = 'WAITING'
    win: str | None = None
    lock: threading.Lock = field(default_factory=threading.Lock)


def room_list():
    with rooms_lock:
        return 'ROOMS EMPTY' if not rooms else 'ROOMS ' + ';'.join(
            f'{r.name}:{len(r.players)}/2:{r.status}' for r in rooms.values())


def reset_room(r: Room):
    r.board[:] = ['.'] * 9
    r.turn, r.status, r.win = 'X', 'WAITING', None


def snapshot(r: Room):
    b = ''.join(r.board)
    for p in list(r.players.values()):
        p.send(f'BOARD {b}')
        p.send(f'STATE {r.status}')
        if r.status == 'WAITING':
            p.send(f'INFO Комната {r.name} создана. Ожидание второго игрока.')
        elif r.status == 'IN_PROGRESS':
            p.send(f'TURN {r.turn}')
            p.send('INFO Ваш ход.' if p.sym == r.turn else 'INFO Ход соперника.')
        elif r.status == 'WIN':
            p.send('RESULT WIN' if p.sym == r.win else 'RESULT LOSE')
        elif r.status == 'DRAW':
            p.send('RESULT DRAW')


def detach(c: Client, reason='Соперник покинул комнату. Комната закрыта.'):
    if not c.room:
        return
    with rooms_lock:
        r = rooms.pop(c.room, None)
    old = c.room
    c.room = c.sym = None
    if not r:
        return
    with r.lock:
        others = [p for p in r.players.values() if p is not c]
        players = ', '.join(f'{p.nick or p.addr}:{sym}' for sym, p in r.players.items()) or 'пусто'
        r.players.clear()
        reset_room(r)
    log(f'Комната {old} закрыта. Участники до закрытия: {players}')
    for p in others:
        p.room = p.sym = None
        p.send(f'INFO {reason}')
        p.send(f'LEFT {old}')


def register(c: Client, nick: str):
    if not nick or ' ' in nick:
        return c.send('ERROR Некорректный ник.')
    with clients_lock:
        if any(x is not c and x.active and x.nick == nick for x in clients):
            return c.send('ERROR Такой ник уже занят.')
    c.nick = nick
    log(f'Регистрация клиента: {nick} {c.addr}')
    c.send(f'OK Вы зарегистрированы как {nick}.')


def need_ready(c: Client):
    if not c.nick:
        c.send('ERROR Сначала выполните регистрацию.')
        return False
    if c.room:
        c.send('ERROR Сначала выйдите из текущей комнаты командой LEAVE.')
        return False
    return True


def create(c: Client, name: str):
    if not need_ready(c) or not name:
        return
    with rooms_lock:
        if name in rooms:
            return c.send('ERROR Комната с таким именем уже существует.')
        r = rooms[name] = Room(name)
        r.players['X'] = c
    c.room, c.sym = name, 'X'
    log(f'Комната создана: {name}. Игрок X: {c.nick}')
    c.send(f'JOINED {name} X')
    c.send(f'OK Комната {name} создана. Вы играете за X.')
    snapshot(r)


def join(c: Client, name: str):
    if not need_ready(c):
        return
    with rooms_lock:
        r = rooms.get(name)
    if not r:
        return c.send('ERROR Комната не найдена.')
    with r.lock:
        if r.status != 'WAITING' or len(r.players) >= 2:
            return c.send('ERROR В комнате уже идет игра или она заполнена.')
        r.players['O'] = c
        r.status = 'IN_PROGRESS'
        creator = r.players.get('X')
    c.room, c.sym = name, 'O'
    opp = creator.nick if creator and creator.nick else 'unknown'
    log(f'Вход в комнату {name}: X={opp}, O={c.nick}. Игра началась.')
    c.send(f'JOINED {name} O')
    c.send(f'OK Вы вошли в комнату {name}. Вы играете за O.')
    if creator:
        creator.send(f'START {name} X {c.nick}')
    c.send(f'START {name} O {opp}')
    snapshot(r)


def leave(c: Client):
    if not c.room:
        return c.send('ERROR Вы не находитесь в комнате.')
    name = c.room
    log(f'Игрок {c.nick} покидает комнату {name}')
    detach(c)
    c.send(f'LEFT {name}')
    c.send('OK Вы вышли из комнаты.')


def move(c: Client, row: str, col: str):
    if not (c.room and c.sym):
        return c.send('ERROR Сначала войдите в комнату.')
    try:
        row, col = int(row), int(col)
        assert row in (1, 2, 3) and col in (1, 2, 3)
    except Exception:
        return c.send('ERROR Координаты должны быть числами от 1 до 3.')

    with rooms_lock:
        r = rooms.get(c.room)
    if not r:
        c.room = c.sym = None
        return c.send('ERROR Комната больше не существует.')

    with r.lock:
        if r.status != 'IN_PROGRESS':
            return c.send('ERROR Игра еще не началась или уже завершена.')
        if r.turn != c.sym:
            return c.send('ERROR Сейчас не ваш ход.')
        i = (row - 1) * 3 + col - 1
        if r.board[i] != '.':
            return c.send('ERROR Клетка уже занята.')
        r.board[i] = c.sym
        w = winner(r.board)
        if w:
            r.status, r.win = 'WIN', w
        elif '.' not in r.board:
            r.status = 'DRAW'
        else:
            r.turn = 'O' if r.turn == 'X' else 'X'
        x = r.players.get('X')
        o = r.players.get('O')
        x_name = x.nick if x and x.nick else 'unknown'
        o_name = o.nick if o and o.nick else 'unknown'
        board_now = board_view(r.board)
        status = r.status
        turn = r.turn
        win = r.win

    log(f'Ход в комнате {r.name}: {c.nick} ({c.sym}) -> ({row},{col}); поле {board_now}')
    if status == 'WIN':
        winner_name = x_name if win == 'X' else o_name
        loser_name = o_name if win == 'X' else x_name
        log(f'Победа в комнате {r.name}: {winner_name} ({win}) победил {loser_name}')
    elif status == 'DRAW':
        log(f'Ничья в комнате {r.name}: X={x_name}, O={o_name}')
    else:
        next_name = x_name if turn == 'X' else o_name
        log(f'Следующий ход в комнате {r.name}: {next_name} ({turn})')
    snapshot(r)


def help_cmd(c: Client):
    for line in (
        'OK Доступные команды:',
        'INFO REGISTER <nickname>',
        'INFO LIST',
        'INFO CREATE <room_name>',
        'INFO JOIN <room_name>',
        'INFO MOVE <row> <col>',
        'INFO LEAVE',
        'INFO HELP',
        'INFO QUIT',
    ):
        c.send(line)


def handle(c: Client, line: str):
    parts = line.split()
    if not parts:
        return True
    cmd, args = parts[0].upper(), parts[1:]
    try:
        {
            'REGISTER': lambda: register(c, args[0]) if len(args) == 1 else c.send('ERROR Формат: REGISTER <nickname>'),
            'LIST': lambda: c.send(room_list()),
            'CREATE': lambda: create(c, args[0]) if len(args) == 1 else c.send('ERROR Формат: CREATE <room_name>'),
            'JOIN': lambda: join(c, args[0]) if len(args) == 1 else c.send('ERROR Формат: JOIN <room_name>'),
            'MOVE': lambda: move(c, args[0], args[1]) if len(args) == 2 else c.send('ERROR Формат: MOVE <row> <col>'),
            'LEAVE': lambda: leave(c),
            'HELP': lambda: help_cmd(c),
            'QUIT': lambda: c.send('BYE До свидания.'),
        }[cmd]()
        return cmd != 'QUIT'
    except KeyError:
        c.send('ERROR Неизвестная команда. Используйте HELP.')
        return True


def remove(c: Client, reason='disconnect'):
    if c.room:
        detach(c, 'Соперник отключился. Комната закрыта.')
    name = c.nick or '<не зарегистрирован>'
    if reason == 'quit':
        log(f'Клиент вышел по команде QUIT: {name} {c.addr}')
    else:
        log(f'Клиент отключился: {name} {c.addr}')
    c.active = False
    with clients_lock:
        if c in clients:
            clients.remove(c)
    close_sock(c.sock)


def session(sock, addr):
    c = Client(sock, addr)
    left_by_quit = False
    with clients_lock:
        clients.append(c)
    c.send('OK Добро пожаловать на сервер крестиков-ноликов.')
    c.send('INFO Сначала выполните REGISTER <nickname>.')
    c.send('INFO Для справки используйте HELP.')
    try:
        f = sock.makefile('r', encoding='utf-8', newline='\n')
        while c.active and not shutdown.is_set():
            line = f.readline()
            if not line:
                break
            keep_running = handle(c, line.strip())
            if not keep_running:
                left_by_quit = True
                break
    except (OSError, ConnectionResetError):
        pass
    finally:
        remove(c, 'quit' if left_by_quit else 'disconnect')


def stop(*_):
    shutdown.set()
    if server_sock:
        close_sock(server_sock)
    with clients_lock:
        snap = list(clients)
    for c in snap:
        c.send('INFO Сервер завершает работу.')
        c.send('BYE Соединение закрыто сервером.')
        c.active = False
        close_sock(c.sock)


def run(host, port):
    global server_sock
    server_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server_sock.bind((host, port))
    server_sock.listen()
    server_sock.settimeout(1)
    log(f'Запущен на {host}:{port}')
    log('Нажмите Ctrl+C для остановки сервера')
    signal.signal(signal.SIGINT, stop)
    signal.signal(signal.SIGTERM, stop)
    try:
        while not shutdown.is_set():
            try:
                sock, addr = server_sock.accept()
                log(f'Подключение: {addr}')
                threading.Thread(target=session, args=(sock, addr), daemon=True).start()
            except socket.timeout:
                pass
            except OSError:
                break
    finally:
        stop()
        log('Остановлен')


if __name__ == '__main__':
    p = argparse.ArgumentParser(description='TCP сервер игры Крестики-нолики 3x3')
    p.add_argument('--host', default='127.0.0.1')
    p.add_argument('--port', type=int, default=5000)
    a = p.parse_args()
    run(a.host, a.port)
