#
# generating a 2D heat map from ascii data
#

set title "%(title)s"
unset key
set tic scale 0

# Color runs from white to blue to black
#set palette defined (0 "blue",17 "#00ffff",33 "white",50 "yellow",  66 "red",100 "#990000",101 "grey") #Color range
#set palette rgbformula -7,2,-7 # green color range
set palette rgb 33,13,10
set cbrange [0:1] #Range of z-axis data
#set cblabel "Number of shared nodes"
#unset cbtics

set xrange [-0.5:%(row_count)s.5-1]
set yrange [-0.5:%(row_count)s.5-1]
set size square

#set labels for rows and columns
set xtics (%(row_descriptions)s) nomirror rotate by -90 offset 0, -2.0
set ytics (%(row_descriptions)s)

set term postscript landscape enhanced color solid font ",20"
set output "%(output_file)s.eps" #Name of output file

set view map
splot '%(input_file)s' matrix with image #name of input file

