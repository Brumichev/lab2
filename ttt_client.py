import argparse, socket, threading

stop = threading.Event()
state = {'board': '.' * 9, 'room': None, 'sym': None, 'turn': None, 'status': None}
lock = threading.Lock()


def send(sock, text):
    sock.sendall((text + '\n').encode())


def draw(board):
    c = [(' ' if x == '.' else x) for x in board]
    rows = [f' {c[i]} | {c[i+1]} | {c[i+2]} ' for i in (0, 3, 6)]
    return '\n-----------\n'.join(rows)


def show_rooms(text):
    if text.strip() == 'EMPTY':
        return print('\n[КОМНАТЫ] Нет доступных комнат.\n')
    print('\n[КОМНАТЫ]')
    for item in text.split(';'):
        try:
            name, players, status = item.split(':')
            print(f'- {name}: игроков {players}, статус {status}')
        except ValueError:
            print(f'- {item}')
    print()


def reset_room(name=None):
    with lock:
        if name is None or state['room'] == name:
            state.update({'board': '.' * 9, 'room': None, 'sym': None, 'turn': None, 'status': None})


def receiver(sock):
    try:
        f = sock.makefile('r', encoding='utf-8', newline='\n')
        while not stop.is_set():
            line = f.readline()
            if not line:
                print('\n[СИСТЕМА] Соединение с сервером закрыто.')
                break
            line = line.strip()
            if not line:
                continue
            tag, _, data = line.partition(' ')
            if tag in {'OK', 'ERROR', 'INFO', 'RESULT'}:
                names = {'OK': 'OK', 'ERROR': 'ОШИБКА', 'INFO': 'ИНФО', 'RESULT': 'РЕЗУЛЬТАТ'}
                print(f"\n[{names[tag]}] {data}")
            elif tag == 'ROOMS':
                show_rooms(data)
            elif tag == 'JOINED':
                room, sym = data.split(maxsplit=1)
                with lock: state.update({'room': room, 'sym': sym})
                print(f'\n[ИГРА] Вы в комнате {room}. Ваш символ: {sym}')
            elif tag == 'START':
                room, sym, opp = data.split(maxsplit=2)
                with lock: state.update({'room': room, 'sym': sym})
                print(f'\n[СТАРТ] Игра началась в комнате {room}. Вы играете за {sym}. Соперник: {opp}')
            elif tag == 'BOARD':
                with lock: state['board'] = data
                print('\n[ПОЛЕ]')
                print(draw(data))
            elif tag == 'STATE':
                with lock: state['status'] = data
                print(f'\n[СТАТУС] {data}')
            elif tag == 'TURN':
                with lock:
                    state['turn'] = data
                    mine = state['sym'] == data
                print(f"\n[ХОД] Сейчас ход: {data} ({'ваш' if mine else 'соперника'})")
            elif tag == 'LEFT':
                reset_room(data)
                print(f'\n[ИГРА] Комната {data} закрыта.')
            elif tag == 'BYE':
                print(f'\n[СИСТЕМА] {data}')
                break
            else:
                print(f'\n[СЕРВЕР] {line}')
    except (OSError, ConnectionResetError):
        if not stop.is_set():
            print('\n[СИСТЕМА] Потеряно соединение с сервером.')
    stop.set()


def help_text():
    print('''\nКоманды клиента:
  /create <room_name>   создать комнату
  /join <room_name>     подключиться к комнате
  /list                 показать список комнат
  /move <row> <col>     сделать ход, координаты от 1 до 3
  /leave                выйти из комнаты
  /help                 показать справку
  /quit                 выйти из программы\n''')


def loop(sock):
    help_text()
    while not stop.is_set():
        try:
            s = input('> ').strip()
        except (EOFError, KeyboardInterrupt):
            print()
            s = '/quit'
        if not s:
            continue
        parts = s.split()
        cmd = parts[0].lower()
        try:
            if cmd in {'/create', '/join'} and len(parts) == 2:
                send(sock, f'{cmd[1:].upper()} {parts[1]}')
            elif cmd == '/list':
                send(sock, 'LIST')
            elif cmd == '/move' and len(parts) == 3:
                send(sock, f'MOVE {parts[1]} {parts[2]}')
            elif cmd == '/leave':
                send(sock, 'LEAVE')
            elif cmd == '/help':
                help_text()
            elif cmd == '/quit':
                send(sock, 'QUIT')
                break
            else:
                print('Неверная команда. Используйте /help')
        except OSError:
            print('Соединение с сервером потеряно.')
            break
    stop.set()


def main():
    p = argparse.ArgumentParser(description='TCP клиент игры Крестики-нолики 3x3')
    p.add_argument('--host', default='127.0.0.1')
    p.add_argument('--port', type=int, default=5000)
    a = p.parse_args()
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.connect((a.host, a.port))
        print(f'Подключено к серверу {a.host}:{a.port}')
    except OSError as e:
        return print(f'Не удалось подключиться к серверу: {e}')

    threading.Thread(target=receiver, args=(sock,), daemon=True).start()
    nick = input('Введите ваш ник: ').strip()
    while not nick:
        nick = input('Ник не может быть пустым. Введите ваш ник: ').strip()
    send(sock, f'REGISTER {nick}')
    try:
        loop(sock)
    finally:
        stop.set()
        close = getattr(sock, 'close', None)
        try: sock.shutdown(socket.SHUT_RDWR)
        except OSError: pass
        if close: close()


if __name__ == '__main__':
    main()
