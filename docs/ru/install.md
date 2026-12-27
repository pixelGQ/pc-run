# Установка

С нуля до первого задания примерно за полчаса. Почти всё это время займут одна загрузка и сборка системного образа на ПК.

[English](../install.md)

1. [Подготовьте ПК](#1-подготовьте-пк): Hyper-V и ssh
2. [Подготовьте Linux](#2-подготовьте-linux): программы и вход без пароля
3. [Установите pc-run](#3-установите-pc-run)
4. [Создайте виртуальную машину](#4-создайте-виртуальную-машину)
5. [Соберите системный образ](#5-соберите-системный-образ)
6. [Запустите первое задание](#6-запустите-первое-задание)

Запутались? Начиная с шага 3 работает **`pc-run --check`**. Команда называет первое, чего не хватает, и подсказывает, какой командой это исправить. Она только смотрит: на ПК попадает лишь её собственный скрипт.

## 1. Подготовьте ПК

Нужны Windows 10 или 11 в редакции Pro или Enterprise (в Home нет Hyper-V), 9 ГБ свободной памяти и 80 ГБ свободного места на диске. Мы пробовали на Windows 11 Pro.

Откройте PowerShell **от имени администратора** и включите Hyper-V, систему виртуальных машин в Windows. ПК перезагрузится:

```powershell
Enable-WindowsOptionalFeature -Online -FeatureName Microsoft-Hyper-V -All
```

После перезагрузки, снова от имени администратора, установите ssh-сервер и назначьте ему оболочкой PowerShell:

```powershell
Add-WindowsCapability -Online -Name OpenSSH.Server~~~~0.0.1.0
Set-Service sshd -StartupType Automatic
Start-Service sshd
New-ItemProperty -Force -PropertyType String -Path HKLM:\SOFTWARE\OpenSSH -Name DefaultShell -Value C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe
```

Команды взяты по страницам Microsoft о [Hyper-V](https://learn.microsoft.com/windows-server/virtualization/hyper-v/get-started/install-hyper-v) и [OpenSSH](https://learn.microsoft.com/windows-server/administration/openssh/openssh_install_firstuse). Если оболочкой останется `cmd.exe`, не заработает ничего.

## 2. Подготовьте Linux

Программы для Ubuntu 24.04:

```sh
sudo apt-get install python3 git openssh-client libarchive13t64
```

В других системах нужны Python 3.9 или новее по пути `/usr/bin/python3`, git 2.31 или новее, `ssh`, `scp` и `libarchive.so.13`. Для проекта с пакетами понадобятся ещё [Docker](https://docs.docker.com/engine/install/) и `squashfs-tools` 4.5 или новее, `iproute2`, для pnpm `python3-yaml`, а для uv Python 3.11 или `python3-tomli`. Чего не хватает, скажет `pc-run --check`.

**Вход без пароля.** Создайте ключ, если его ещё нет, и выведите его открытую часть:

```sh
ssh-keygen -t ed25519
cat ~/.ssh/id_ed25519.pub
```

Эту строку нужно добавить в файл на ПК. Если ваша учётная запись Windows входит в администраторы, это файл `C:\ProgramData\ssh\administrators_authorized_keys`. В PowerShell от имени администратора:

```powershell
Add-Content C:\ProgramData\ssh\administrators_authorized_keys 'ssh-ed25519 AAAA... the whole line'
icacls C:\ProgramData\ssh\administrators_authorized_keys /inheritance:r /grant "*S-1-5-32-544:F" /grant "*S-1-5-18:F"
```

Вместо `ssh-ed25519 AAAA... the whole line` вставьте свою строку целиком.

Для обычной учётной записи это файл `.ssh\authorized_keys` в её папке пользователя, а сама запись должна состоять в группе Hyper-V Administrators.

Дайте ПК имя в файле `~/.ssh/config` на Linux:

```
Host my-pc
    HostName 192.168.1.4
    User your-windows-name
```

Затем один раз войдите вручную, сравните показанный ключ с ключом самого ПК и ответьте yes:

```sh
ssh my-pc
```

После этого команда `ssh -o BatchMode=yes my-pc exit` должна завершаться без вопросов. Если ПК засыпает, когда он вам нужен, измените его настройки питания: разбудить его `pc-run` не может.

> **Знайте, какой доступ вы даёте.** `pc-run` может делать на ПК всё, что может эта учётная запись. То же самое сможет любой, кто может воспользоваться этим ключом на вашей машине с Linux. А учётная запись, которой разрешён Docker, может получить права root на машине с Linux.

## 3. Установите pc-run

```sh
git clone https://github.com/pixelGQ/pc-run.git
cd pc-run
./install.sh
```

Программа попадёт в `~/.local/libexec/pc-run`, а команда в `~/.local/bin/pc-run`. Папка с командой должна быть в вашем `PATH`. Права root не нужны.

Запишите имя своего ПК в `~/.config/pc-run/config.json`:

```json
{
  "ssh": "my-pc"
}
```

Теперь `pc-run --check` должна показывать `ok` вплоть до строки `Windows PowerShell as the shell of ssh`. У всех остальных настроек есть значения по умолчанию, см. [Справочник](reference.md#configjson).

## 4. Создайте виртуальную машину

```sh
pc-run --setup
```

Команда создаёт три вещи: папку `C:\PC-Run\run`, закрытую от других учётных записей ПК; relay, маленькую программу-посредник на ПК, которая передаёт данные; виртуальную машину, пока выключенную. Это занимает секунды. Скрипт, который это делает, остаётся там в папке `.pc-run` вашей учётной записи. Больше ничего не меняется: ни правил брандмауэра, ни ключей реестра, ни служб.

Не создавайте `C:\PC-Run` вручную. Windows разрешает любой учётной записи менять то, что создано прямо в `C:\`, поэтому такую папку `pc-run` не примет.

## 5. Соберите системный образ

Виртуальная машина запускается с образа, в котором есть Ubuntu, Python и Node. Его собирают один раз, на ПК. На это уйдёт от 5 до 15 минут, 860 МБ загрузки и на время сборки 45 ГБ свободного места. Останется занято 2,4 ГБ.

Скопируйте папку `image` в свою папку пользователя на ПК. На Linux, в папке `pc-run`, которую вы клонировали:

```sh
scp -r image my-pc:pc-run-image-scripts
```

На ПК, в PowerShell **от имени администратора**:

```powershell
cd ~\pc-run-image-scripts
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\build-image.ps1 -Folder C:\PC-Run\image
Copy-Item C:\PC-Run\image\base.vhdx C:\PC-Run\Ubuntu.vhdx
```

Скрипт скачивает Ubuntu и Node, сверяет их с контрольными суммами, которые записаны в нём самом, собирает образ и один раз запускает его для проверки. Конец вывода должен выглядеть так:

```
PC-RUN-IMAGE proven
ok    Ubuntu: Ubuntu 24.04.5 LTS, 7.0.0-1020-azure
...
ok    nothing failed
```

Файл нужно именно скопировать, а не переместить: у перемещённого файла остаются старые права, и он не будет принят. Подробнее об образе: [image/README.md](../../image/README.md) (на английском).

## 6. Запустите первое задание

В папке одного из своих проектов, в терминале:

```sh
pc-run --connect
```

Команда показывает, какие файлы уйдут на ПК, а какие останутся, спрашивает, что нужно проекту, и ничего не записывает, пока вы не введёте `yes`. Все её вопросы разобраны на странице [Подключить проект](connect-a-project.md). Затем:

```sh
pc-run -- git log -1
```

```
pc-run: the guest on the PC sleeps, starting it
...
pc-run: exit 0 | 0.1 s on the PC, 11.3 s around it | 0 MB memory
```

Вот и всё. Теперь всегда так: `pc-run -- <ваша команда>`.

## Потом

**Обновить.** `git pull`, `./install.sh`, затем `pc-run --setup` и `pc-run --refresh`. Ваши настройки сохранятся. Если образ нужно собрать заново, об этом сказано в [описании выпуска](https://github.com/pixelGQ/pc-run/releases).

**На время освободить ПК.** После `pc-run --pause 30 gaming` новые задания не запускаются 30 минут. `pc-run --off` сразу выключает виртуальную машину и обрывает идущие задания.

## Удаление

1. `pc-run --remove` удаляет виртуальную машину, её программу-посредник, папку `C:\PC-Run\run` со всеми пакетами в ней и свои скрипты в папке `.pc-run` вашей учётной записи на ПК.
2. `./install.sh --undo` удаляет программу с машины с Linux. Ваши настройки в `~/.config/pc-run` и кэш в `~/.cache/pc-run` остаются. Если они не нужны, удалите их сами.
3. То, что вы сами положили на ПК, остаётся. В PowerShell от имени администратора: `Remove-Item -Recurse -Force C:\PC-Run, ~\pc-run-image-scripts`
4. Если ssh вы настраивали только ради этого, уберите свой ключ из `C:\ProgramData\ssh\administrators_authorized_keys`: с ним на ПК всё ещё можно войти. Hyper-V и сервер ssh остаются, пока вы не выключите их в Windows сами.

Чтобы убрать только один проект: `pc-run --forget NAME`, где `NAME` это его имя.
