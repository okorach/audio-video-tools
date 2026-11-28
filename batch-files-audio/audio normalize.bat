::
:: media-tools
:: Copyright (C) 2019-2026 Olivier Korach
:: mailto:olivier.korach AT gmail DOT com
::
:: This program is free software; you can redistribute it and/or
:: modify it under the terms of the GNU Lesser General Public
:: License as published by the Free Software Foundation; either
:: version 3 of the License, or (at your option) any later version.
::
:: This program is distributed in the hope that it will be useful,
:: but WITHOUT ANY WARRANTY; without even the implied warranty of
:: MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the GNU
:: Lesser General Public License for more details.
::
:: You should have received a copy of the GNU Lesser General Public License
:: along with this program; if not, write to the Free Software Foundation,
:: Inc., 51 Franklin Street, Fifth Floor, Boston, MA  02110-1301, USA.
::

setlocal
if "%~1"=="" goto ask
audiotool volume -i %* --normalize --audio_only
goto :eof

:ask
set "paths="
set /p "paths=Folders or disk drives to normalize, space separated, eg: D:\ or D:\Music E:\Photos ? "
if not defined paths goto :eof
audiotool volume -i %paths% --normalize --audio_only
