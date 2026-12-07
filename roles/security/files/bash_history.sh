# Bu dosya /etc/profile.d/bash_history_ozel.sh olarak olusturulmalı veya kopyalanmalı

alias disklerozet='lsblk -o NAME,SIZE,FSTYPE,TYPE,MOUNTPOINT'
alias diskler='lsblk -po NAME,MOUNTPOINT,FSTYPE,SIZE,VENDOR,MODEL,TRAN,TYPE,PARTLABEL'
alias decomment='grep -E -v "^[[:space:]]*((#|;|//).*)" '


export HISTSIZE=999999
export HISTTIMEFORMAT="%Y/%h/%d - %H:%M:%S  : "
export HISTFILE="$HOME/.bash_history-"`date +%Y%m`

export histappend=on
export histreedit=on
export histverify=on

shopt -s histappend
shopt -s histreedit

alias pspgsql='ps --forest -C postgres -o ppid,pid,etime,cmd'

alias llsh='ls -lsha'


alias rplst="subscription-manager repos --list | grep 'Repo ID' |awk '{print \$3}' |egrep -v 'debug|atomic|e4s|eus' |sort "
