# RHEL 9 Kickstart File
# Version: 1.0
# Description: Automated RHEL 9 installation

# Use text mode installation
text

# System language
lang es_MX.UTF-8

# Keyboard layout
keyboard latam

# System timezone
timezone America/Monterrey --utc


# Static IP configuration
network --device=enp1s0 --bootproto=static --ip=192.168.122.90 --netmask=255.255.255.0 --gateway=192.168.122.1 --nameserver=8.8.8.8,8.8.4.4 --hostname=pdns2 --activate

# System authorization
# auth --enableshadow --passalgo=sha512

# SELinux configuration
selinux --enforcing

# Firewall configuration
firewall --enabled --service=ssh

# System services
services --enabled="sshd,chronyd"

# System bootloader
bootloader --location=mbr --boot-drive=vda

# Partition clearing
clearpart --all --initlabel

# Disk partitioning
part /boot --fstype="xfs" --size=1024
part /boot/efi --fstype="efi" --size=200 --fsoptions="umask=0077,shortname=winnt"
part pv.01 --size=1 --grow

volgroup vg_system pv.01
logvol / --fstype="xfs" --name=lv_root --vgname=vg_system --size=20480
logvol /var --fstype="xfs" --name=lv_var --vgname=vg_system --size=10240
logvol /var/log --fstype="xfs" --name=lv_var_log --vgname=vg_system --size=1024
logvol /var/log/audit --fstype="xfs" --name=lv_audit --vgname=vg_system --size=1024
logvol /home --fstype="xfs" --name=lv_home --vgname=vg_system --size=4096
logvol swap --fstype="swap" --name=lv_swap --vgname=vg_system --size=2048

# User creation with hashed password
rootpw --iscrypted $6$35OH7XMLG2x22u6J$gJh737F2qdxOzdr9Btg8xYE4D3m4lGY8a14EaX52Tu4VDAOJUJQeoJjfvrL8oVpjnk9Uq4AW8pQZRb87CGxll1 
user --name=monitor --iscrypted --password=$6$2chsirGfgYq.xDlz$qEes.5oKAyL3GuNtpmTO71ZpgfUZp6Bh/FvZxvZEWSj/FX/NhLKscA6dgz4viz5zdccrEEipMr3BMTlGIU0Ep1 --groups=users --gecos="System Administrator" --shell=/bin/bash

sshkey --username=root "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIN6J0xcCDH8eWFE5UKHVwSNceHs9smrrueb8bNmSlZ2+ dtovarvielmas@gmail.com"

# Package selection
%packages
@^minimal-environment
@core
chrony
%end

# Post-installation scripts
%post
# Update system
# dnf update -y

# Configure chrony
echo "server time.nist.gov iburst" >> /etc/chrony.conf
echo "server time.google.com iburst" >> /etc/chrony.conf

# activar llave
echo "PermitRootLogin without-password" > /etc/ssh/sshd_config.d/01-permitrootlogin.conf

# Rebuild initramfs
dracut -f

%end

# Reboot after installation
reboot