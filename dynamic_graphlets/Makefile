cppfilename=count_tmp_graphlets

all: count_serial count_parallel ncount gdvs_static gdvs_dynamic

count_serial: ./src/${cppfilename}.cpp
	g++ -o ${cppfilename} ./src/${cppfilename}.cpp -O2

count_parallel: ./src/${cppfilename}.cpp
	g++ -o ${cppfilename}_openmp ./src/${cppfilename}.cpp -O2 -fopenmp
    
gdvs_dynamic: ./src/gdvs_dynamic.cpp
	g++ -o gdvs_dynamic ./src/gdvs_dynamic.cpp -O2

gdvs_static: ./src/gdvs_static.cpp
	g++ -o gdvs_static ./src/gdvs_static.cpp -O2
    
ncount: ./src/ncount.cpp
	g++ -o ncount ./src/ncount.cpp -O3 -funroll-loops

clean:
	@- /bin/rm -fv ${cppfilename} ${cppfilename}_openmp gdvs_dynamic gdvs_static ncount